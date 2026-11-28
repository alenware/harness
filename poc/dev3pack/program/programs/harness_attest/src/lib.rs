//! harness_attest: records that an authorised runner attested a candidate
//! (by its SHA-256 file-tree digest) against a policy, and that reviewers
//! approved it. Code, logs and evidence stay off-chain; only hashes, a gate
//! mask and the decision live here.
//!
//! The rules themselves live in the `attest_logic` crate.

use anchor_lang::prelude::*;
use attest_logic::{self as logic, LogicError, MAX_MEMBERS};

// Placeholder id. Replace it with the real program id before deploying
// (see README, "Despliegue en devnet").
declare_id!("Fg6PaFpoGXkYsidMpWTK6W2BeZ7FEfcYkg476zPFsLnS");

pub const POLICY_SEED: &[u8] = b"policy";
pub const ATTESTATION_SEED: &[u8] = b"attestation";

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
    }
}
