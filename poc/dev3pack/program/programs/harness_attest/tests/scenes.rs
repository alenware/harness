//! Program-level tests: load the built .so into LiteSVM (in-process VM, no
//! validator, no network) and replay the demo scenes. Run `anchor build`
//! first. All keypairs are throwaway keys created inside this test process.

use {
    anchor_lang::{
        error::ERROR_CODE_OFFSET, solana_program::instruction::Instruction, AccountDeserialize,
        InstructionData, ToAccountMetas,
    },
    attest_logic::{ALL_GATES, GATE_PROTECTED, GATE_TESTS, GATE_TYPES},
    harness_attest::{
        accounts, instruction, Attestation, Bounty, BountyStatus, HarnessError, Status,
    },
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};
use anchor_lang::prelude::Pubkey;

const POLICY_ID: [u8; 32] = [0xA0; 32];
const BASE: [u8; 32] = [0xB0; 32];
const CANDIDATE_R1: [u8; 32] = [0xC1; 32];
const CANDIDATE_R2: [u8; 32] = [0xC2; 32];
const TAMPERED: [u8; 32] = [0xEE; 32];
const REPORT: [u8; 32] = [0xD0; 32];
const OTHER_BASE: [u8; 32] = [0xB1; 32];
const BOUNTY: u64 = 2_000_000_000;
const NEVER: i64 = i64::MAX;

struct Env {
    svm: LiteSVM,
    authority: Keypair,
    runner: Keypair,
    reviewer: Keypair,
    // Listed as a reviewer too, so only the self-approval rule can stop it.
    author: Keypair,
    stranger: Keypair,
    policy: Pubkey,
}

fn setup() -> Env {
    let mut svm = LiteSVM::new();
    let bytes = include_bytes!("../../../target/deploy/harness_attest.so");
    svm.add_program(harness_attest::id(), bytes).unwrap();
    let (authority, runner, reviewer, author, stranger) =
        (Keypair::new(), Keypair::new(), Keypair::new(), Keypair::new(), Keypair::new());
    for k in [&authority, &runner, &reviewer, &author, &stranger] {
        // In-process test VM only; this is not a cluster airdrop.
        svm.airdrop(&k.pubkey(), 10_000_000_000).unwrap();
    }
    let (policy, _) = Pubkey::find_program_address(
        &[b"policy", authority.pubkey().as_ref(), &POLICY_ID],
        &harness_attest::id(),
    );
    let mut env = Env { svm, authority, runner, reviewer, author, stranger, policy };
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::InitPolicy {
            policy_id: POLICY_ID,
            required_gates_mask: ALL_GATES,
            required_approvals: 1,
            runners: vec![env.runner.pubkey()],
            reviewers: vec![env.reviewer.pubkey(), env.author.pubkey()],
        }
        .data(),
        accounts::InitPolicy {
            authority: env.authority.pubkey(),
            policy: env.policy,
            system_program: anchor_lang::system_program::ID,
        }
        .to_account_metas(None),
    );
    let authority = env.authority.insecure_clone();
    send(&mut env.svm, ix, &authority).expect("init_policy");
    env
}

/// Sends one instruction; returns the logs on success or the error text.
fn send(svm: &mut LiteSVM, ix: Instruction, signer: &Keypair) -> Result<Vec<String>, String> {
    let blockhash = svm.latest_blockhash();
    let msg = Message::new_with_blockhash(&[ix], Some(&signer.pubkey()), &blockhash);
    let tx = VersionedTransaction::try_new(VersionedMessage::Legacy(msg), &[signer]).unwrap();
    let res = svm.send_transaction(tx);
    // New blockhash so an identical retry is not rejected as a duplicate.
    svm.expire_blockhash();
    res.map(|m| m.logs).map_err(|f| format!("{:?}", f.err))
}

fn code(e: HarnessError) -> String {
    format!("Custom({})", ERROR_CODE_OFFSET + e as u32)
}

fn attestation_pda(env: &Env, digest: &[u8; 32]) -> Pubkey {
    Pubkey::find_program_address(
        &[b"attestation", env.policy.as_ref(), digest],
        &harness_attest::id(),
    )
    .0
}

fn attest(env: &mut Env, signer: &Keypair, digest: [u8; 32], mask: u8) -> Result<Vec<String>, String> {
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::Attest {
            candidate_digest: digest,
            base_digest: BASE,
            report_hash: REPORT,
            gates_passed_mask: mask,
            blocking_findings: 0,
            author: env.author.pubkey(),
        }
        .data(),
        accounts::Attest {
            runner: signer.pubkey(),
            policy: env.policy,
            attestation: attestation_pda(env, &digest),
            system_program: anchor_lang::system_program::ID,
        }
        .to_account_metas(None),
    );
    send(&mut env.svm, ix, signer)
}

fn approve(env: &mut Env, signer: &Keypair, digest: [u8; 32]) -> Result<Vec<String>, String> {
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::Approve { candidate_digest: digest }.data(),
        accounts::Approve {
            reviewer: signer.pubkey(),
            policy: env.policy,
            attestation: attestation_pda(env, &digest),
        }
        .to_account_metas(None),
    );
    send(&mut env.svm, ix, signer)
}

/// Verifies `presented` against the attestation account of `attested`.
fn verify(env: &mut Env, attested: [u8; 32], presented: [u8; 32]) -> Result<Vec<String>, String> {
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::Verify { presented_digest: presented }.data(),
        accounts::Verify { policy: env.policy, attestation: attestation_pda(env, &attested) }
            .to_account_metas(None),
    );
    let payer = env.stranger.insecure_clone();
    send(&mut env.svm, ix, &payer)
}

fn status(env: &Env, digest: &[u8; 32]) -> Status {
    let acc = env.svm.get_account(&attestation_pda(env, digest)).unwrap();
    Attestation::try_deserialize(&mut acc.data.as_slice()).unwrap().status
}

#[test]
fn scene1_round1_blocked_and_approve_rejected() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    attest(&mut env, &runner, CANDIDATE_R1, GATE_PROTECTED | GATE_TESTS | GATE_TYPES).unwrap();
    assert_eq!(status(&env, &CANDIDATE_R1), Status::Blocked);
    let err = approve(&mut env, &reviewer, CANDIDATE_R1).unwrap_err();
    assert!(err.contains(&code(HarnessError::PolicyNotMet)), "{err}");
    let err = verify(&mut env, CANDIDATE_R1, CANDIDATE_R1).unwrap_err();
    assert!(err.contains(&code(HarnessError::NotApproved)), "{err}");
}

#[test]
fn scene2_round2_approved_and_verified() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    assert_eq!(status(&env, &CANDIDATE_R2), Status::Approvable);
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    assert_eq!(status(&env, &CANDIDATE_R2), Status::Approved);
    let logs = verify(&mut env, CANDIDATE_R2, CANDIDATE_R2).unwrap();
    assert!(logs.iter().any(|l| l.starts_with("Program data: ")), "no event: {logs:?}");
}

#[test]
fn scene3_tampered_digest_mismatch() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    let err = verify(&mut env, CANDIDATE_R2, TAMPERED).unwrap_err();
    assert!(err.contains(&code(HarnessError::CandidateMismatch)), "{err}");
    // Normal client path: derive the PDA from the tampered digest. No account
    // exists there, so the call fails and the candidate counts as not approved.
    assert!(env.svm.get_account(&attestation_pda(&env, &TAMPERED)).is_none());
    assert!(verify(&mut env, TAMPERED, TAMPERED).is_err());
}

#[test]
fn unauthorized_runner_and_reviewer_rejected() {
    let mut env = setup();
    let stranger = env.stranger.insecure_clone();
    let runner = env.runner.insecure_clone();
    let err = attest(&mut env, &stranger, CANDIDATE_R2, ALL_GATES).unwrap_err();
    assert!(err.contains(&code(HarnessError::UnauthorizedRunner)), "{err}");
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    let err = approve(&mut env, &stranger, CANDIDATE_R2).unwrap_err();
    assert!(err.contains(&code(HarnessError::UnauthorizedReviewer)), "{err}");
}

#[test]
fn duplicate_approval_and_reattest_rejected() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    let err = approve(&mut env, &reviewer, CANDIDATE_R2).unwrap_err();
    assert!(err.contains(&code(HarnessError::AlreadyApproved)), "{err}");
    // `init` refuses a second attestation for the same (policy, candidate).
    assert!(attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).is_err());
}

#[test]
fn author_cannot_approve_own_candidate() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    let author = env.author.insecure_clone();
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    let err = approve(&mut env, &author, CANDIDATE_R2).unwrap_err();
    assert!(err.contains(&code(HarnessError::SelfApproval)), "{err}");
    assert_eq!(status(&env, &CANDIDATE_R2), Status::Approvable);
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    assert_eq!(status(&env, &CANDIDATE_R2), Status::Approved);
}

// ---- Bounty: the funder is `authority`; the money can only reach `author`.

fn bounty_pda(env: &Env, base: &[u8; 32]) -> Pubkey {
    Pubkey::find_program_address(
        &[b"bounty", env.policy.as_ref(), env.authority.pubkey().as_ref(), base],
        &harness_attest::id(),
    )
    .0
}

fn open_bounty(env: &mut Env, base: [u8; 32], amount: u64, expires_at: i64) -> Result<Vec<String>, String> {
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::OpenBounty { base_digest: base, amount, expires_at }.data(),
        accounts::OpenBounty {
            funder: env.authority.pubkey(),
            policy: env.policy,
            bounty: bounty_pda(env, &base),
            system_program: anchor_lang::system_program::ID,
        }
        .to_account_metas(None),
    );
    let funder = env.authority.insecure_clone();
    send(&mut env.svm, ix, &funder)
}

/// Claims the bounty for `base` with the attestation of `digest`, paying `to`.
/// Sent by the stranger: anyone may trigger the payment.
fn claim(env: &mut Env, base: [u8; 32], digest: [u8; 32], to: Pubkey) -> Result<Vec<String>, String> {
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::ClaimBounty {}.data(),
        accounts::ClaimBounty {
            policy: env.policy,
            bounty: bounty_pda(env, &base),
            attestation: attestation_pda(env, &digest),
            author: to,
        }
        .to_account_metas(None),
    );
    let payer = env.stranger.insecure_clone();
    send(&mut env.svm, ix, &payer)
}

fn refund(env: &mut Env, signer: &Keypair, base: [u8; 32]) -> Result<Vec<String>, String> {
    let ix = Instruction::new_with_bytes(
        harness_attest::id(),
        &instruction::RefundBounty {}.data(),
        accounts::RefundBounty { funder: signer.pubkey(), bounty: bounty_pda(env, &base) }
            .to_account_metas(None),
    );
    send(&mut env.svm, ix, signer)
}

fn bounty(env: &Env, base: &[u8; 32]) -> Bounty {
    let acc = env.svm.get_account(&bounty_pda(env, base)).unwrap();
    Bounty::try_deserialize(&mut acc.data.as_slice()).unwrap()
}

fn lamports(env: &Env, key: &Pubkey) -> u64 {
    env.svm.get_account(key).map(|a| a.lamports).unwrap_or(0)
}

#[test]
fn bounty_pays_the_author_once_approved() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    let author = env.author.pubkey();
    open_bounty(&mut env, BASE, BOUNTY, NEVER).unwrap();
    let escrow_before = lamports(&env, &bounty_pda(&env, &BASE));
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    let author_before = lamports(&env, &author);

    let logs = claim(&mut env, BASE, CANDIDATE_R2, author).unwrap();
    assert!(logs.iter().any(|l| l.starts_with("Program data: ")), "no event: {logs:?}");
    assert_eq!(lamports(&env, &author), author_before + BOUNTY);
    assert_eq!(lamports(&env, &bounty_pda(&env, &BASE)), escrow_before - BOUNTY);
    let b = bounty(&env, &BASE);
    assert_eq!(b.status, BountyStatus::Paid);
    assert_eq!(b.paid_candidate, CANDIDATE_R2);

    let err = claim(&mut env, BASE, CANDIDATE_R2, author).unwrap_err();
    assert!(err.contains(&code(HarnessError::BountyClosed)), "{err}");
    assert_eq!(lamports(&env, &author), author_before + BOUNTY);
}

#[test]
fn bounty_stays_locked_until_approval() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let author = env.author.pubkey();
    open_bounty(&mut env, BASE, BOUNTY, NEVER).unwrap();
    let escrow = lamports(&env, &bounty_pda(&env, &BASE));
    // Round 1: gates missing, Blocked.
    attest(&mut env, &runner, CANDIDATE_R1, GATE_PROTECTED | GATE_TESTS | GATE_TYPES).unwrap();
    let err = claim(&mut env, BASE, CANDIDATE_R1, author).unwrap_err();
    assert!(err.contains(&code(HarnessError::NotApproved)), "{err}");
    // Round 2: all gates pass but no reviewer has signed yet.
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    let err = claim(&mut env, BASE, CANDIDATE_R2, author).unwrap_err();
    assert!(err.contains(&code(HarnessError::NotApproved)), "{err}");
    assert_eq!(lamports(&env, &bounty_pda(&env, &BASE)), escrow);
    assert_eq!(bounty(&env, &BASE).status, BountyStatus::Open);
}

#[test]
fn bounty_cannot_be_redirected() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    let stranger = env.stranger.pubkey();
    let author = env.author.pubkey();
    open_bounty(&mut env, BASE, BOUNTY, NEVER).unwrap();
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    // Someone else names themselves as the recipient.
    let err = claim(&mut env, BASE, CANDIDATE_R2, stranger).unwrap_err();
    assert!(err.contains(&code(HarnessError::WrongAuthor)), "{err}");
    // A tampered candidate has no attestation account, so there is nothing to claim with.
    assert!(claim(&mut env, BASE, TAMPERED, author).is_err());
    assert_eq!(bounty(&env, &BASE).status, BountyStatus::Open);
}

#[test]
fn bounty_for_another_task_is_not_paid() {
    let mut env = setup();
    let runner = env.runner.insecure_clone();
    let reviewer = env.reviewer.insecure_clone();
    let author = env.author.pubkey();
    open_bounty(&mut env, OTHER_BASE, BOUNTY, NEVER).unwrap();
    // Approved work, but it starts from BASE, not from the tree the bounty names.
    attest(&mut env, &runner, CANDIDATE_R2, ALL_GATES).unwrap();
    approve(&mut env, &reviewer, CANDIDATE_R2).unwrap();
    let err = claim(&mut env, OTHER_BASE, CANDIDATE_R2, author).unwrap_err();
    assert!(err.contains(&code(HarnessError::BaseMismatch)), "{err}");
}

#[test]
fn bounty_refund_only_after_deadline_and_only_to_funder() {
    let mut env = setup();
    let funder = env.authority.insecure_clone();
    let stranger = env.stranger.insecure_clone();
    let err = open_bounty(&mut env, BASE, 0, NEVER).unwrap_err();
    assert!(err.contains(&code(HarnessError::InvalidAmount)), "{err}");

    open_bounty(&mut env, BASE, BOUNTY, NEVER).unwrap();
    let err = refund(&mut env, &funder, BASE).unwrap_err();
    assert!(err.contains(&code(HarnessError::BountyNotExpired)), "{err}");

    // Deadline already in the past: refundable at once.
    open_bounty(&mut env, OTHER_BASE, BOUNTY, 0).unwrap();
    let err = refund(&mut env, &stranger, OTHER_BASE).unwrap_err();
    assert!(err.contains(&code(HarnessError::WrongFunder)), "{err}");
    let escrow = lamports(&env, &bounty_pda(&env, &OTHER_BASE));
    refund(&mut env, &funder, OTHER_BASE).unwrap();
    assert_eq!(lamports(&env, &bounty_pda(&env, &OTHER_BASE)), escrow - BOUNTY);
    assert_eq!(bounty(&env, &OTHER_BASE).status, BountyStatus::Refunded);
    let err = refund(&mut env, &funder, OTHER_BASE).unwrap_err();
    assert!(err.contains(&code(HarnessError::BountyClosed)), "{err}");
}
