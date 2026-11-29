use anchor_lang::compat::solana_instructions_sysvar::{
    self as instructions, load_current_index_checked, load_instruction_at_checked,
};
use anchor_lang::prelude::*;
use anchor_lang::system_program::{self, Transfer};

// Stable LiteSVM address, distinct from the shared Harness escrow.
declare_id!("J4yy55LisaE1tdVpVib57K43cr7mHzb95KBkgk4izt8N");

pub const ED25519_PROGRAM_ID: Pubkey =
    Pubkey::from_str_const("Ed25519SigVerify111111111111111111111111111");
pub const RECEIPT_DOMAIN: &[u8] = b"dev3pack/bend-receipt/v2";
const THRESHOLD: u8 = 2;
const OFFSETS_SIZE: usize = 14;
const PUBLIC_KEY_OFFSET: usize = 2 + OFFSETS_SIZE * THRESHOLD as usize;
const SIGNATURE_OFFSET: usize = PUBLIC_KEY_OFFSET + 32;
const SIGNER_SIZE: usize = 32 + 64;
const MESSAGE_OFFSET: usize = PUBLIC_KEY_OFFSET + SIGNER_SIZE * THRESHOLD as usize;

#[program]
pub mod speed_limiter_escrow {
    use super::*;

    pub fn open(
        ctx: Context<Open>,
        bounty_id: [u8; 32],
        policy_digest: [u8; 32],
        law_digest: [u8; 32],
        checker_digest: [u8; 32],
        verifiers: [Pubkey; 2],
        threshold: u8,
        deadline_slot: u64,
        amount: u64,
    ) -> Result<()> {
        require!(amount > 0, EscrowError::EmptyBounty);
        require!(
            threshold == THRESHOLD && verifiers[0] != verifiers[1],
            EscrowError::InvalidVerifierPolicy
        );
        require!(
            deadline_slot > Clock::get()?.slot,
            EscrowError::BountyExpired
        );
        system_program::transfer(
            CpiContext::new(
                system_program::ID,
                Transfer {
                    from: ctx.accounts.funder.to_account_info(),
                    to: ctx.accounts.bounty.to_account_info(),
                },
            ),
            amount,
        )?;
        ctx.accounts.bounty.set_inner(Bounty {
            bounty_id,
            funder: ctx.accounts.funder.key(),
            verifiers,
            threshold,
            policy_digest,
            law_digest,
            checker_digest,
            deadline_slot,
            amount,
            state: BountyState::Open,
        });
        Ok(())
    }

    pub fn submit(
        ctx: Context<Submit>,
        candidate_digest: [u8; 32],
        proof_digest: [u8; 32],
    ) -> Result<()> {
        ctx.accounts.bounty.check_accepting()?;
        ctx.accounts.submission.set_inner(Submission {
            bounty: ctx.accounts.bounty.key(),
            author: ctx.accounts.author.key(),
            candidate_digest,
            proof_digest,
            verified: false,
        });
        Ok(())
    }

    pub fn record_verification(ctx: Context<RecordVerification>) -> Result<()> {
        let bounty = &mut ctx.accounts.bounty;
        let submission = &mut ctx.accounts.submission;
        bounty.check_accepting()?;

        let receipt = ReceiptMessage {
            program: crate::ID,
            funder: bounty.funder,
            bounty_id: bounty.bounty_id,
            policy_digest: bounty.policy_digest,
            author: submission.author,
            law_digest: bounty.law_digest,
            checker_digest: bounty.checker_digest,
            candidate_digest: submission.candidate_digest,
            proof_digest: submission.proof_digest,
            deadline_slot: bounty.deadline_slot,
        };
        check_signed_receipt(
            &ctx.accounts.instructions.to_account_info(),
            &bounty.verifiers,
            &receipt.signing_bytes()?,
        )?;
        submission.verified = true;
        bounty.state = BountyState::Verified;
        Ok(())
    }

    pub fn finalize_and_pay(ctx: Context<FinalizeAndPay>) -> Result<()> {
        let bounty = &mut ctx.accounts.bounty;
        require!(bounty.state != BountyState::Paid, EscrowError::AlreadyPaid);
        require!(
            bounty.state == BountyState::Verified && ctx.accounts.submission.verified,
            EscrowError::MissingVerification
        );
        bounty.state = BountyState::Paid;
        let amount = bounty.amount;
        bounty.sub_lamports(amount)?;
        ctx.accounts.author.add_lamports(amount)?;
        Ok(())
    }

    pub fn refund(ctx: Context<Refund>) -> Result<()> {
        let bounty = &mut ctx.accounts.bounty;
        require!(bounty.state == BountyState::Open, EscrowError::BountyClosed);
        require!(
            Clock::get()?.slot >= bounty.deadline_slot,
            EscrowError::RefundTooEarly
        );
        bounty.state = BountyState::Refunded;
        let amount = bounty.amount;
        bounty.sub_lamports(amount)?;
        ctx.accounts.funder.add_lamports(amount)?;
        Ok(())
    }
}

fn check_signed_receipt(
    instructions_account: &AccountInfo<'_>,
    verifiers: &[Pubkey; 2],
    message: &[u8],
) -> Result<()> {
    let current = load_current_index_checked(instructions_account)?;
    let previous = current
        .checked_sub(1)
        .ok_or_else(|| error!(EscrowError::MissingEd25519Instruction))?;
    let ix = load_instruction_at_checked(usize::from(previous), instructions_account)?;
    require!(
        ix.program_id == ED25519_PROGRAM_ID && ix.accounts.is_empty(),
        EscrowError::MissingEd25519Instruction
    );

    require!(
        ix.data.len() == MESSAGE_OFFSET + message.len() && ix.data[..2] == [THRESHOLD, 0],
        EscrowError::InvalidEd25519Instruction
    );
    for index in 0..usize::from(THRESHOLD) {
        let key_displacement = SIGNER_SIZE * index;
        let expected = [
            (SIGNATURE_OFFSET + key_displacement) as u16,
            u16::MAX,
            (PUBLIC_KEY_OFFSET + key_displacement) as u16,
            u16::MAX,
            MESSAGE_OFFSET as u16,
            message.len() as u16,
            u16::MAX,
        ];
        let offset = 2 + index * OFFSETS_SIZE;
        require!(
            ix.data[offset..offset + OFFSETS_SIZE]
                .chunks_exact(2)
                .zip(expected)
                .all(|(bytes, value)| bytes == value.to_le_bytes()),
            EscrowError::InvalidEd25519Instruction
        );
    }
    let first = &ix.data[PUBLIC_KEY_OFFSET..SIGNATURE_OFFSET];
    let second = &ix.data[PUBLIC_KEY_OFFSET + SIGNER_SIZE..SIGNATURE_OFFSET + SIGNER_SIZE];
    require!(first != second, EscrowError::DuplicateVerifier);
    require!(
        verifiers
            .iter()
            .all(|key| key.as_ref() == first || key.as_ref() == second),
        EscrowError::WrongVerifier
    );
    require!(
        ix.data[MESSAGE_OFFSET..] == *message,
        EscrowError::ReceiptMismatch
    );
    Ok(())
}

#[derive(Accounts)]
#[instruction(bounty_id: [u8; 32])]
pub struct Open<'info> {
    #[account(mut)]
    pub funder: Signer<'info>,
    #[account(
        init,
        payer = funder,
        space = 8 + Bounty::INIT_SPACE,
        seeds = [b"bounty", funder.key().as_ref(), bounty_id.as_ref()],
        bump,
    )]
    pub bounty: Account<'info, Bounty>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
#[instruction(candidate_digest: [u8; 32], proof_digest: [u8; 32])]
pub struct Submit<'info> {
    #[account(mut)]
    pub author: Signer<'info>,
    pub bounty: Account<'info, Bounty>,
    #[account(
        init,
        payer = author,
        space = 8 + Submission::INIT_SPACE,
        seeds = [
            b"submission", bounty.key().as_ref(), author.key().as_ref(),
            candidate_digest.as_ref(), proof_digest.as_ref(),
        ],
        bump,
    )]
    pub submission: Account<'info, Submission>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
pub struct RecordVerification<'info> {
    #[account(mut)]
    pub bounty: Account<'info, Bounty>,
    #[account(mut, has_one = bounty)]
    pub submission: Account<'info, Submission>,
    /// CHECK: the instructions sysvar address and its native instruction layout are checked.
    #[account(address = instructions::ID)]
    pub instructions: UncheckedAccount<'info>,
}

#[derive(Accounts)]
pub struct FinalizeAndPay<'info> {
    #[account(mut)]
    pub bounty: Account<'info, Bounty>,
    #[account(has_one = bounty, has_one = author)]
    pub submission: Account<'info, Submission>,
    #[account(mut)]
    pub author: SystemAccount<'info>,
}

#[derive(Accounts)]
pub struct Refund<'info> {
    #[account(mut, has_one = funder)]
    pub bounty: Account<'info, Bounty>,
    #[account(mut)]
    pub funder: Signer<'info>,
}

#[derive(AnchorSerialize, AnchorDeserialize, Clone, Copy, InitSpace, PartialEq, Eq)]
pub enum BountyState {
    Open,
    Verified,
    Paid,
    Refunded,
}

#[account]
#[derive(InitSpace)]
pub struct Bounty {
    pub bounty_id: [u8; 32],
    pub funder: Pubkey,
    pub verifiers: [Pubkey; 2],
    pub threshold: u8,
    pub policy_digest: [u8; 32],
    pub law_digest: [u8; 32],
    pub checker_digest: [u8; 32],
    pub deadline_slot: u64,
    pub amount: u64,
    pub state: BountyState,
}

impl Bounty {
    fn check_accepting(&self) -> Result<()> {
        require!(self.state == BountyState::Open, EscrowError::BountyClosed);
        require!(
            Clock::get()?.slot < self.deadline_slot,
            EscrowError::BountyExpired
        );
        Ok(())
    }
}

#[account]
#[derive(InitSpace)]
pub struct Submission {
    pub bounty: Pubkey,
    pub author: Pubkey,
    pub candidate_digest: [u8; 32],
    pub proof_digest: [u8; 32],
    pub verified: bool,
}

#[derive(AnchorSerialize, Clone)]
pub struct ReceiptMessage {
    pub program: Pubkey,
    pub funder: Pubkey,
    pub bounty_id: [u8; 32],
    pub policy_digest: [u8; 32],
    pub author: Pubkey,
    pub law_digest: [u8; 32],
    pub checker_digest: [u8; 32],
    pub candidate_digest: [u8; 32],
    pub proof_digest: [u8; 32],
    pub deadline_slot: u64,
}

impl ReceiptMessage {
    pub fn signing_bytes(&self) -> Result<Vec<u8>> {
        let mut bytes = RECEIPT_DOMAIN.to_vec();
        self.serialize(&mut bytes)
            .map_err(|_| error!(EscrowError::ReceiptMismatch))?;
        Ok(bytes)
    }
}

#[error_code]
pub enum EscrowError {
    #[msg("The bounty amount must be positive")]
    EmptyBounty,
    #[msg("An Ed25519 key is outside the bounty's verifier policy")]
    WrongVerifier,
    #[msg("The receipt does not bind this exact bounty, author, candidate, proof and policy")]
    ReceiptMismatch,
    #[msg("The submission has no accepted proof")]
    MissingVerification,
    #[msg("The bounty has already paid")]
    AlreadyPaid,
    #[msg("The preceding instruction must verify the receipt with Solana Ed25519")]
    MissingEd25519Instruction,
    #[msg("The Ed25519 instruction must verify two signatures over the same receipt")]
    InvalidEd25519Instruction,
    #[msg("The bounty is no longer accepting submissions")]
    BountyClosed,
    #[msg("The bounty deadline has passed")]
    BountyExpired,
    #[msg("The bounty deadline has not been reached")]
    RefundTooEarly,
    #[msg("The bounty requires two distinct verifier keys and a threshold of two")]
    InvalidVerifierPolicy,
    #[msg("A verifier key can only be counted once")]
    DuplicateVerifier,
}
