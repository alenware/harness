use anchor_lang::prelude::*;
use anchor_lang::system_program::{self, Transfer};

// Stable LiteSVM address, distinct from the shared Harness escrow.
declare_id!("J4yy55LisaE1tdVpVib57K43cr7mHzb95KBkgk4izt8N");

#[program]
pub mod speed_limiter_escrow {
    use super::*;

    pub fn open(
        ctx: Context<Open>,
        bounty_id: [u8; 32],
        law_digest: [u8; 32],
        checker_digest: [u8; 32],
        verifier: Pubkey,
        amount: u64,
    ) -> Result<()> {
        require!(amount > 0, EscrowError::EmptyBounty);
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
            verifier,
            law_digest,
            checker_digest,
            amount,
            paid: false,
        });
        Ok(())
    }

    pub fn submit(
        ctx: Context<Submit>,
        candidate_digest: [u8; 32],
        proof_digest: [u8; 32],
    ) -> Result<()> {
        require!(!ctx.accounts.bounty.paid, EscrowError::AlreadyPaid);
        ctx.accounts.submission.set_inner(Submission {
            bounty: ctx.accounts.bounty.key(),
            author: ctx.accounts.author.key(),
            candidate_digest,
            proof_digest,
            verified: false,
        });
        Ok(())
    }

    pub fn record_verification(ctx: Context<RecordVerification>, receipt: Receipt) -> Result<()> {
        let bounty = &ctx.accounts.bounty;
        let submission = &mut ctx.accounts.submission;
        require!(!bounty.paid, EscrowError::AlreadyPaid);
        require_keys_eq!(
            ctx.accounts.verifier.key(),
            bounty.verifier,
            EscrowError::WrongVerifier
        );
        require!(
            receipt.bounty == bounty.key()
                && receipt.submission == submission.key()
                && receipt.author == submission.author
                && receipt.law_digest == bounty.law_digest
                && receipt.checker_digest == bounty.checker_digest
                && receipt.candidate_digest == submission.candidate_digest
                && receipt.proof_digest == submission.proof_digest,
            EscrowError::ReceiptMismatch
        );
        require!(!submission.verified, EscrowError::AlreadyVerified);
        submission.verified = true;
        Ok(())
    }

    pub fn finalize_and_pay(ctx: Context<FinalizeAndPay>) -> Result<()> {
        let bounty = &mut ctx.accounts.bounty;
        require!(!bounty.paid, EscrowError::AlreadyPaid);
        require!(
            ctx.accounts.submission.verified,
            EscrowError::MissingVerification
        );
        bounty.paid = true;
        let amount = bounty.amount;
        bounty.sub_lamports(amount)?;
        ctx.accounts.author.add_lamports(amount)?;
        Ok(())
    }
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
        bump
    )]
    pub bounty: Account<'info, Bounty>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
#[instruction(candidate_digest: [u8; 32])]
pub struct Submit<'info> {
    #[account(mut)]
    pub author: Signer<'info>,
    pub bounty: Account<'info, Bounty>,
    #[account(
        init,
        payer = author,
        space = 8 + Submission::INIT_SPACE,
        seeds = [b"submission", bounty.key().as_ref(), author.key().as_ref(), candidate_digest.as_ref()],
        bump
    )]
    pub submission: Account<'info, Submission>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
pub struct RecordVerification<'info> {
    pub verifier: Signer<'info>,
    pub bounty: Account<'info, Bounty>,
    #[account(mut, has_one = bounty)]
    pub submission: Account<'info, Submission>,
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

#[account]
#[derive(InitSpace)]
pub struct Bounty {
    pub bounty_id: [u8; 32],
    pub funder: Pubkey,
    pub verifier: Pubkey,
    pub law_digest: [u8; 32],
    pub checker_digest: [u8; 32],
    pub amount: u64,
    pub paid: bool,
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

#[derive(AnchorSerialize, AnchorDeserialize, Clone)]
pub struct Receipt {
    pub bounty: Pubkey,
    pub submission: Pubkey,
    pub author: Pubkey,
    pub law_digest: [u8; 32],
    pub checker_digest: [u8; 32],
    pub candidate_digest: [u8; 32],
    pub proof_digest: [u8; 32],
}

#[error_code]
pub enum EscrowError {
    #[msg("The bounty amount must be positive")]
    EmptyBounty,
    #[msg("Only the verifier identified when the bounty opened can record a proof")]
    WrongVerifier,
    #[msg("The receipt does not bind this exact bounty, candidate, proof and policy")]
    ReceiptMismatch,
    #[msg("The submission already has an accepted receipt")]
    AlreadyVerified,
    #[msg("The submission has no accepted proof")]
    MissingVerification,
    #[msg("The bounty has already paid")]
    AlreadyPaid,
}
