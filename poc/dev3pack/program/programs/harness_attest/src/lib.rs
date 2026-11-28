//! harness_attest: records that an authorised runner attested a candidate
//! (by its SHA-256 file-tree digest) against a policy, and that reviewers
//! approved it. Code, logs and evidence stay off-chain; only hashes, a gate
//! mask and the decision live here.
//!
//! A bounty holds lamports for one task (one base tree) and pays the declared
//! author of a candidate only once that candidate is Approved.
//!
//! The rules themselves live in the `attest_logic` crate.

use anchor_lang::prelude::*;
use anchor_lang::system_program;
use attest_logic::{self as logic, LogicError, MAX_MEMBERS};

// Placeholder id. Replace it with the real program id before deploying
// (see README, "Despliegue en devnet").
declare_id!("Fg6PaFpoGXkYsidMpWTK6W2BeZ7FEfcYkg476zPFsLnS");

pub const POLICY_SEED: &[u8] = b"policy";
pub const ATTESTATION_SEED: &[u8] = b"attestation";
pub const BOUNTY_SEED: &[u8] = b"bounty";

#[program]
pub mod harness_attest {
    use super::*;

    pub fn init_policy(
        ctx: Context<InitPolicy>,
        policy_id: [u8; 32],
        required_gates_mask: u8,
        required_approvals: u8,
        runners: Vec<Pubkey>,
        reviewers: Vec<Pubkey>,
    ) -> Result<()> {
        logic::validate_policy(
            required_gates_mask,
            required_approvals,
            runners.len(),
            reviewers.len(),
        )
        .map_err(to_err)?;
        let policy = &mut ctx.accounts.policy;
        policy.authority = ctx.accounts.authority.key();
        policy.policy_id = policy_id;
        policy.required_gates_mask = required_gates_mask;
        policy.required_approvals = required_approvals;
        policy.runners = runners;
        policy.reviewers = reviewers;
        policy.bump = ctx.bumps.policy;
        Ok(())
    }

    pub fn attest(
        ctx: Context<Attest>,
        candidate_digest: [u8; 32],
        base_digest: [u8; 32],
        report_hash: [u8; 32],
        gates_passed_mask: u8,
        blocking_findings: u16,
        author: Pubkey,
    ) -> Result<()> {
        let policy = &ctx.accounts.policy;
        let runner = ctx.accounts.runner.key();
        logic::check_runner(&policy.runners, &runner).map_err(to_err)?;
        let status = logic::initial_status(
            gates_passed_mask,
            policy.required_gates_mask,
            blocking_findings,
        )
        .map_err(to_err)?;

        let clock = Clock::get()?;
        let att = &mut ctx.accounts.attestation;
        att.policy = policy.key();
        att.candidate_digest = candidate_digest;
        att.base_digest = base_digest;
        att.report_hash = report_hash;
        att.gates_passed_mask = gates_passed_mask;
        att.blocking_findings = blocking_findings;
        att.runner = runner;
        att.author = author;
        att.status = status.into();
        att.approvals = Vec::new();
        att.slot = clock.slot;
        att.unix_timestamp = clock.unix_timestamp;
        att.bump = ctx.bumps.attestation;

        emit!(Attested {
            policy: att.policy,
            candidate_digest,
            report_hash,
            gates_passed_mask,
            blocking_findings,
            runner,
            author,
            status: att.status,
        });
        Ok(())
    }

    pub fn approve(ctx: Context<Approve>, candidate_digest: [u8; 32]) -> Result<()> {
        let policy = &ctx.accounts.policy;
        let reviewer = ctx.accounts.reviewer.key();
        let att = &mut ctx.accounts.attestation;
        let author = att.author;
        let status = logic::apply_approval(
            att.status.into(),
            &mut att.approvals,
            &policy.reviewers,
            reviewer,
            &author,
            policy.required_approvals,
        )
        .map_err(to_err)?;
        att.status = status.into();

        emit!(Approved {
            policy: att.policy,
            candidate_digest,
            reviewer,
            approvals: att.approvals.len() as u8,
            status: att.status,
        });
        Ok(())
    }

    /// Read-only check. Fails unless `presented_digest` is the attested
    /// candidate and its status is Approved.
    pub fn verify(ctx: Context<Verify>, presented_digest: [u8; 32]) -> Result<()> {
        let att = &ctx.accounts.attestation;
        logic::check_verify(&presented_digest, &att.candidate_digest, att.status.into())
            .map_err(to_err)?;
        emit!(Verified {
            policy: att.policy,
            candidate_digest: att.candidate_digest,
            report_hash: att.report_hash,
            approvals: att.approvals.len() as u8,
        });
        Ok(())
    }

    /// Locks `amount` lamports for work that starts from `base_digest`.
    pub fn open_bounty(
        ctx: Context<OpenBounty>,
        base_digest: [u8; 32],
        amount: u64,
        expires_at: i64,
    ) -> Result<()> {
        logic::validate_bounty(amount).map_err(to_err)?;
        system_program::transfer(
            CpiContext::new(
                system_program::ID,
                system_program::Transfer {
                    from: ctx.accounts.funder.to_account_info(),
                    to: ctx.accounts.bounty.to_account_info(),
                },
            ),
            amount,
        )?;
        let bounty = &mut ctx.accounts.bounty;
        bounty.policy = ctx.accounts.policy.key();
        bounty.funder = ctx.accounts.funder.key();
        bounty.base_digest = base_digest;
        bounty.amount = amount;
        bounty.expires_at = expires_at;
        bounty.status = BountyStatus::Open;
        bounty.paid_candidate = [0; 32];
        bounty.bump = ctx.bumps.bounty;

        emit!(BountyOpened {
            policy: bounty.policy,
            funder: bounty.funder,
            base_digest,
            amount,
            expires_at,
        });
        Ok(())
    }

    /// Pays the bounty to the author declared in an Approved attestation.
    /// Anyone may send this; the money can only go to that author.
    pub fn claim_bounty(ctx: Context<ClaimBounty>) -> Result<()> {
        let att = &ctx.accounts.attestation;
        let bounty = &mut ctx.accounts.bounty;
        logic::check_bounty_claim(
            bounty.status == BountyStatus::Open,
            &bounty.base_digest,
            &att.base_digest,
            att.status.into(),
        )
        .map_err(to_err)?;
        bounty.status = BountyStatus::Paid;
        bounty.paid_candidate = att.candidate_digest;
        let amount = bounty.amount;
        bounty.sub_lamports(amount)?;
        ctx.accounts.author.add_lamports(amount)?;

        emit!(BountyPaid {
            policy: bounty.policy,
            base_digest: bounty.base_digest,
            candidate_digest: att.candidate_digest,
            author: att.author,
            amount,
        });
        Ok(())
    }

    /// Returns an unpaid bounty to its funder once the deadline has passed.
    pub fn refund_bounty(ctx: Context<RefundBounty>) -> Result<()> {
        let now = Clock::get()?.unix_timestamp;
        let bounty = &mut ctx.accounts.bounty;
        logic::check_bounty_refund(bounty.status == BountyStatus::Open, now, bounty.expires_at)
            .map_err(to_err)?;
        bounty.status = BountyStatus::Refunded;
        let amount = bounty.amount;
        bounty.sub_lamports(amount)?;
        ctx.accounts.funder.add_lamports(amount)?;

        emit!(BountyRefunded {
            policy: bounty.policy,
            base_digest: bounty.base_digest,
            funder: bounty.funder,
            amount,
        });
        Ok(())
    }
}

#[derive(Accounts)]
#[instruction(policy_id: [u8; 32])]
pub struct InitPolicy<'info> {
    #[account(mut)]
    pub authority: Signer<'info>,
    #[account(
        init,
        payer = authority,
        space = 8 + Policy::INIT_SPACE,
        seeds = [POLICY_SEED, authority.key().as_ref(), policy_id.as_ref()],
        bump,
    )]
    pub policy: Account<'info, Policy>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
#[instruction(candidate_digest: [u8; 32])]
pub struct Attest<'info> {
    #[account(mut)]
    pub runner: Signer<'info>,
    pub policy: Account<'info, Policy>,
    // `init` makes a second attest for the same (policy, candidate) fail.
    #[account(
        init,
        payer = runner,
        space = 8 + Attestation::INIT_SPACE,
        seeds = [ATTESTATION_SEED, policy.key().as_ref(), candidate_digest.as_ref()],
        bump,
    )]
    pub attestation: Account<'info, Attestation>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
#[instruction(candidate_digest: [u8; 32])]
pub struct Approve<'info> {
    pub reviewer: Signer<'info>,
    pub policy: Account<'info, Policy>,
    #[account(
        mut,
        has_one = policy,
        seeds = [ATTESTATION_SEED, policy.key().as_ref(), candidate_digest.as_ref()],
        bump = attestation.bump,
    )]
    pub attestation: Account<'info, Attestation>,
}

// No seeds constraint on purpose: the caller may pass any attestation of this
// policy, and the digest comparison inside `verify` reports CandidateMismatch.
#[derive(Accounts)]
pub struct Verify<'info> {
    pub policy: Account<'info, Policy>,
    #[account(has_one = policy)]
    pub attestation: Account<'info, Attestation>,
}

#[derive(Accounts)]
#[instruction(base_digest: [u8; 32])]
pub struct OpenBounty<'info> {
    #[account(mut)]
    pub funder: Signer<'info>,
    pub policy: Account<'info, Policy>,
    // One bounty per (policy, funder, base tree).
    #[account(
        init,
        payer = funder,
        space = 8 + Bounty::INIT_SPACE,
        seeds = [BOUNTY_SEED, policy.key().as_ref(), funder.key().as_ref(), base_digest.as_ref()],
        bump,
    )]
    pub bounty: Account<'info, Bounty>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
pub struct ClaimBounty<'info> {
    pub policy: Account<'info, Policy>,
    #[account(mut, has_one = policy)]
    pub bounty: Account<'info, Bounty>,
    #[account(has_one = policy)]
    pub attestation: Account<'info, Attestation>,
    #[account(mut, address = attestation.author @ HarnessError::WrongAuthor)]
    pub author: SystemAccount<'info>,
}

#[derive(Accounts)]
pub struct RefundBounty<'info> {
    #[account(mut)]
    pub funder: Signer<'info>,
    #[account(mut, has_one = funder @ HarnessError::WrongFunder)]
    pub bounty: Account<'info, Bounty>,
}

#[account]
#[derive(InitSpace)]
pub struct Policy {
    pub authority: Pubkey,
    pub policy_id: [u8; 32],
    pub required_gates_mask: u8,
    pub required_approvals: u8,
    #[max_len(MAX_MEMBERS)]
    pub runners: Vec<Pubkey>,
    #[max_len(MAX_MEMBERS)]
    pub reviewers: Vec<Pubkey>,
    pub bump: u8,
}

#[account]
#[derive(InitSpace)]
pub struct Attestation {
    pub policy: Pubkey,
    pub candidate_digest: [u8; 32],
    pub base_digest: [u8; 32],
    pub report_hash: [u8; 32],
    pub gates_passed_mask: u8,
    pub blocking_findings: u16,
    pub runner: Pubkey,
    // Declared by the runner; the author does not sign. `approve` rejects it.
    pub author: Pubkey,
    pub status: Status,
    #[max_len(MAX_MEMBERS)]
    pub approvals: Vec<Pubkey>,
    pub slot: u64,
    pub unix_timestamp: i64,
    pub bump: u8,
}

#[account]
#[derive(InitSpace)]
pub struct Bounty {
    pub policy: Pubkey,
    pub funder: Pubkey,
    // The tree the work must start from; this is what ties the money to a task.
    pub base_digest: [u8; 32],
    pub amount: u64,
    pub expires_at: i64,
    pub status: BountyStatus,
    // Zero until the bounty is paid.
    pub paid_candidate: [u8; 32],
    pub bump: u8,
}

#[derive(AnchorSerialize, AnchorDeserialize, Clone, Copy, PartialEq, Eq, Debug, InitSpace)]
pub enum BountyStatus {
    Open,
    Paid,
    Refunded,
}

#[derive(AnchorSerialize, AnchorDeserialize, Clone, Copy, PartialEq, Eq, Debug, InitSpace)]
pub enum Status {
    Blocked,
    Approvable,
    Approved,
}

impl From<logic::Status> for Status {
    fn from(s: logic::Status) -> Self {
        match s {
            logic::Status::Blocked => Status::Blocked,
            logic::Status::Approvable => Status::Approvable,
            logic::Status::Approved => Status::Approved,
        }
    }
}

impl From<Status> for logic::Status {
    fn from(s: Status) -> Self {
        match s {
            Status::Blocked => logic::Status::Blocked,
            Status::Approvable => logic::Status::Approvable,
            Status::Approved => logic::Status::Approved,
        }
    }
}

#[event]
pub struct Attested {
    pub policy: Pubkey,
    pub candidate_digest: [u8; 32],
    pub report_hash: [u8; 32],
    pub gates_passed_mask: u8,
    pub blocking_findings: u16,
    pub runner: Pubkey,
    pub author: Pubkey,
    pub status: Status,
}

#[event]
pub struct Approved {
    pub policy: Pubkey,
    pub candidate_digest: [u8; 32],
    pub reviewer: Pubkey,
    pub approvals: u8,
    pub status: Status,
}

#[event]
pub struct Verified {
    pub policy: Pubkey,
    pub candidate_digest: [u8; 32],
    pub report_hash: [u8; 32],
    pub approvals: u8,
}

#[event]
pub struct BountyOpened {
    pub policy: Pubkey,
    pub funder: Pubkey,
    pub base_digest: [u8; 32],
    pub amount: u64,
    pub expires_at: i64,
}

#[event]
pub struct BountyPaid {
    pub policy: Pubkey,
    pub base_digest: [u8; 32],
    pub candidate_digest: [u8; 32],
    pub author: Pubkey,
    pub amount: u64,
}

#[event]
pub struct BountyRefunded {
    pub policy: Pubkey,
    pub base_digest: [u8; 32],
    pub funder: Pubkey,
    pub amount: u64,
}

#[error_code]
pub enum HarnessError {
    #[msg("Invalid policy: 1-4 runners, 1-4 reviewers, 1 <= required_approvals <= reviewers")]
    InvalidPolicy,
    #[msg("Gate mask uses bits outside the five known gates")]
    InvalidMask,
    #[msg("Signer is not a runner of this policy")]
    UnauthorizedRunner,
    #[msg("Signer is not a reviewer of this policy")]
    UnauthorizedReviewer,
    #[msg("Attestation is Blocked: required gates missing or blocking findings")]
    PolicyNotMet,
    #[msg("This reviewer already approved this candidate")]
    AlreadyApproved,
    #[msg("Presented digest does not match the attested candidate")]
    CandidateMismatch,
    #[msg("Candidate is not approved")]
    NotApproved,
    #[msg("Reviewer is the author of this candidate")]
    SelfApproval,
    #[msg("Bounty amount must be greater than zero")]
    InvalidAmount,
    #[msg("Bounty was already paid or refunded")]
    BountyClosed,
    #[msg("Candidate does not start from the base tree this bounty pays for")]
    BaseMismatch,
    #[msg("Bounty deadline has not passed yet")]
    BountyNotExpired,
    #[msg("Recipient is not the author recorded in the attestation")]
    WrongAuthor,
    #[msg("Signer is not the funder of this bounty")]
    WrongFunder,
}

fn to_err(e: LogicError) -> HarnessError {
    match e {
        LogicError::InvalidPolicy => HarnessError::InvalidPolicy,
        LogicError::InvalidMask => HarnessError::InvalidMask,
        LogicError::UnauthorizedRunner => HarnessError::UnauthorizedRunner,
        LogicError::UnauthorizedReviewer => HarnessError::UnauthorizedReviewer,
        LogicError::PolicyNotMet => HarnessError::PolicyNotMet,
        LogicError::AlreadyApproved => HarnessError::AlreadyApproved,
        LogicError::CandidateMismatch => HarnessError::CandidateMismatch,
        LogicError::NotApproved => HarnessError::NotApproved,
        LogicError::SelfApproval => HarnessError::SelfApproval,
        LogicError::InvalidAmount => HarnessError::InvalidAmount,
        LogicError::BountyClosed => HarnessError::BountyClosed,
        LogicError::BaseMismatch => HarnessError::BaseMismatch,
        LogicError::BountyNotExpired => HarnessError::BountyNotExpired,
    }
}
