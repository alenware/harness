//! Decision logic for the `harness_attest` program, with no dependencies.
//!
//! The on-chain program calls these functions and only adds account handling
//! around them, so the rules can be tested with plain `cargo test`.
//! Functions are generic over the key type: the program uses `Pubkey`, the
//! tests use `[u8; 32]`.

/// Gate order used by the off-chain runner. Bit `i` of a mask is gate `i`.
pub const GATES: [&str; 5] = ["protected", "tests", "types", "properties", "fuzz"];
pub const GATE_PROTECTED: u8 = 1 << 0;
pub const GATE_TESTS: u8 = 1 << 1;
pub const GATE_TYPES: u8 = 1 << 2;
pub const GATE_PROPERTIES: u8 = 1 << 3;
pub const GATE_FUZZ: u8 = 1 << 4;
pub const ALL_GATES: u8 = 0b1_1111;

/// Maximum runners, reviewers and approvals stored per account.
pub const MAX_MEMBERS: usize = 4;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    Blocked,
    Approvable,
    Approved,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LogicError {
    InvalidPolicy,
    InvalidMask,
    UnauthorizedRunner,
    UnauthorizedReviewer,
    PolicyNotMet,
    AlreadyApproved,
    CandidateMismatch,
    NotApproved,
    SelfApproval,
    InvalidAmount,
    BountyClosed,
    BaseMismatch,
    BountyNotExpired,
}

/// Checks the parameters of a new policy.
pub fn validate_policy(
    required_gates_mask: u8,
    required_approvals: u8,
    runners: usize,
    reviewers: usize,
) -> Result<(), LogicError> {
    let sizes_ok = (1..=MAX_MEMBERS).contains(&runners) && (1..=MAX_MEMBERS).contains(&reviewers);
    let approvals_ok = required_approvals >= 1 && usize::from(required_approvals) <= reviewers;
    if required_gates_mask & !ALL_GATES != 0 {
        return Err(LogicError::InvalidMask);
    }
    if !sizes_ok || !approvals_ok {
        return Err(LogicError::InvalidPolicy);
    }
    Ok(())
}

/// Every required gate passed.
pub fn gates_satisfied(gates_passed_mask: u8, required_gates_mask: u8) -> bool {
    gates_passed_mask & required_gates_mask == required_gates_mask
}

/// Status of a fresh attestation.
pub fn initial_status(
    gates_passed_mask: u8,
    required_gates_mask: u8,
    blocking_findings: u16,
) -> Result<Status, LogicError> {
    if gates_passed_mask & !ALL_GATES != 0 {
        return Err(LogicError::InvalidMask);
    }
    if gates_satisfied(gates_passed_mask, required_gates_mask) && blocking_findings == 0 {
        Ok(Status::Approvable)
    } else {
        Ok(Status::Blocked)
    }
}

/// The signer of `attest` must be one of the policy's runners.
pub fn check_runner<K: PartialEq>(runners: &[K], signer: &K) -> Result<(), LogicError> {
    if runners.contains(signer) {
        Ok(())
    } else {
        Err(LogicError::UnauthorizedRunner)
    }
}

/// Records one approval and returns the new status.
///
/// `approvals` is only changed when the call succeeds. The author of the
/// candidate can never approve it, even when listed as a reviewer.
pub fn apply_approval<K: PartialEq + Copy>(
    status: Status,
    approvals: &mut Vec<K>,
    reviewers: &[K],
    reviewer: K,
    author: &K,
    required_approvals: u8,
) -> Result<Status, LogicError> {
    if !reviewers.contains(&reviewer) {
        return Err(LogicError::UnauthorizedReviewer);
    }
    if reviewer == *author {
        return Err(LogicError::SelfApproval);
    }
    if status == Status::Blocked {
        return Err(LogicError::PolicyNotMet);
    }
    if approvals.contains(&reviewer) {
        return Err(LogicError::AlreadyApproved);
    }
    // Reviewers are unique-checked above and capped at MAX_MEMBERS, so the
    // list can never grow past MAX_MEMBERS.
    approvals.push(reviewer);
    if approvals.len() >= usize::from(required_approvals) {
        Ok(Status::Approved)
    } else {
        Ok(Status::Approvable)
    }
}

/// Is the presented candidate the attested one, and is it approved?
pub fn check_verify(
    presented_digest: &[u8; 32],
    attested_digest: &[u8; 32],
    status: Status,
) -> Result<(), LogicError> {
    if presented_digest != attested_digest {
        return Err(LogicError::CandidateMismatch);
    }
    if status != Status::Approved {
        return Err(LogicError::NotApproved);
    }
    Ok(())
}

/// A bounty must hold something to pay.
pub fn validate_bounty(amount: u64) -> Result<(), LogicError> {
    if amount == 0 {
        Err(LogicError::InvalidAmount)
    } else {
        Ok(())
    }
}

/// May this attestation collect this bounty?
///
/// The bounty names the base tree the work had to start from, so an approved
/// candidate for another task of the same policy cannot take it.
pub fn check_bounty_claim(
    open: bool,
    bounty_base: &[u8; 32],
    attested_base: &[u8; 32],
    status: Status,
) -> Result<(), LogicError> {
    if !open {
        return Err(LogicError::BountyClosed);
    }
    if bounty_base != attested_base {
        return Err(LogicError::BaseMismatch);
    }
    if status != Status::Approved {
        return Err(LogicError::NotApproved);
    }
    Ok(())
}

/// The funder gets the money back only after the deadline, so the bounty
/// cannot be withdrawn while a candidate is being reviewed.
pub fn check_bounty_refund(open: bool, now: i64, expires_at: i64) -> Result<(), LogicError> {
    if !open {
        return Err(LogicError::BountyClosed);
    }
    if now < expires_at {
        return Err(LogicError::BountyNotExpired);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const RUNNER: [u8; 32] = [1; 32];
    const REVIEWER_A: [u8; 32] = [2; 32];
    const REVIEWER_B: [u8; 32] = [3; 32];
    const STRANGER: [u8; 32] = [9; 32];
    const AUTHOR: [u8; 32] = [7; 32];
    const CANDIDATE: [u8; 32] = [0xC1; 32];
    const TAMPERED: [u8; 32] = [0xC2; 32];
    const ROUND1_MASK: u8 = GATE_PROTECTED | GATE_TESTS | GATE_TYPES;

    #[test]
    fn gate_bits_follow_gate_order() {
        assert_eq!(GATES.len(), 5);
        assert_eq!(GATE_FUZZ, 1 << 4);
        assert_eq!(
            GATE_PROTECTED | GATE_TESTS | GATE_TYPES | GATE_PROPERTIES | GATE_FUZZ,
            ALL_GATES
        );
    }

    #[test]
    fn scene1_round1_without_properties_and_fuzz_is_blocked() {
        let status = initial_status(ROUND1_MASK, ALL_GATES, 0).unwrap();
        assert_eq!(status, Status::Blocked);
        let mut approvals = Vec::new();
        let err = apply_approval(status, &mut approvals, &[REVIEWER_A], REVIEWER_A, &AUTHOR, 1);
        assert_eq!(err, Err(LogicError::PolicyNotMet));
        assert!(approvals.is_empty());
        assert_eq!(check_verify(&CANDIDATE, &CANDIDATE, status), Err(LogicError::NotApproved));
    }

    #[test]
    fn blocking_findings_block_even_with_all_gates() {
        assert_eq!(initial_status(ALL_GATES, ALL_GATES, 1), Ok(Status::Blocked));
    }

    #[test]
    fn scene2_round2_all_gates_approved_and_verified() {
        let status = initial_status(ALL_GATES, ALL_GATES, 0).unwrap();
        assert_eq!(status, Status::Approvable);
        let mut approvals = Vec::new();
        let status = apply_approval(status, &mut approvals, &[REVIEWER_A], REVIEWER_A, &AUTHOR, 1).unwrap();
        assert_eq!(status, Status::Approved);
        assert_eq!(check_verify(&CANDIDATE, &CANDIDATE, status), Ok(()));
    }

    #[test]
    fn scene3_tampered_digest_is_rejected() {
        assert_eq!(
            check_verify(&TAMPERED, &CANDIDATE, Status::Approved),
            Err(LogicError::CandidateMismatch)
        );
    }

    #[test]
    fn two_required_approvals_need_two_reviewers() {
        let reviewers = [REVIEWER_A, REVIEWER_B];
        let mut approvals = Vec::new();
        let s = apply_approval(Status::Approvable, &mut approvals, &reviewers, REVIEWER_A, &AUTHOR, 2);
        assert_eq!(s, Ok(Status::Approvable));
        let s = apply_approval(s.unwrap(), &mut approvals, &reviewers, REVIEWER_B, &AUTHOR, 2);
        assert_eq!(s, Ok(Status::Approved));
    }

    #[test]
    fn unauthorized_runner_is_rejected() {
        assert_eq!(check_runner(&[RUNNER], &STRANGER), Err(LogicError::UnauthorizedRunner));
        assert_eq!(check_runner(&[RUNNER], &RUNNER), Ok(()));
    }

    #[test]
    fn unauthorized_reviewer_is_rejected() {
        let mut approvals = Vec::new();
        let err = apply_approval(Status::Approvable, &mut approvals, &[REVIEWER_A], STRANGER, &AUTHOR, 1);
        assert_eq!(err, Err(LogicError::UnauthorizedReviewer));
        assert!(approvals.is_empty());
    }

    #[test]
    fn duplicate_approval_is_rejected() {
        let reviewers = [REVIEWER_A, REVIEWER_B];
        let mut approvals = Vec::new();
        apply_approval(Status::Approvable, &mut approvals, &reviewers, REVIEWER_A, &AUTHOR, 2).unwrap();
        let err = apply_approval(Status::Approvable, &mut approvals, &reviewers, REVIEWER_A, &AUTHOR, 2);
        assert_eq!(err, Err(LogicError::AlreadyApproved));
        assert_eq!(approvals.len(), 1);
    }

    #[test]
    fn extra_approval_after_approved_keeps_approved() {
        let reviewers = [REVIEWER_A, REVIEWER_B];
        let mut approvals = vec![REVIEWER_A];
        let s = apply_approval(Status::Approved, &mut approvals, &reviewers, REVIEWER_B, &AUTHOR, 1);
        assert_eq!(s, Ok(Status::Approved));
    }

    #[test]
    fn invalid_masks_are_rejected() {
        assert_eq!(initial_status(0b10_0000, ALL_GATES, 0), Err(LogicError::InvalidMask));
        assert_eq!(validate_policy(0b10_0000, 1, 1, 1), Err(LogicError::InvalidMask));
    }

    #[test]
    fn policy_validation() {
        assert_eq!(validate_policy(ALL_GATES, 1, 1, 1), Ok(()));
        assert_eq!(validate_policy(ALL_GATES, 0, 1, 1), Err(LogicError::InvalidPolicy));
        assert_eq!(validate_policy(ALL_GATES, 2, 1, 1), Err(LogicError::InvalidPolicy));
        assert_eq!(validate_policy(ALL_GATES, 1, 0, 1), Err(LogicError::InvalidPolicy));
        assert_eq!(validate_policy(ALL_GATES, 1, 5, 1), Err(LogicError::InvalidPolicy));
        assert_eq!(validate_policy(ALL_GATES, 1, 1, 0), Err(LogicError::InvalidPolicy));
    }

    #[test]
    fn author_cannot_approve_own_candidate() {
        let reviewers = [REVIEWER_A, AUTHOR];
        let mut approvals = Vec::new();
        let err = apply_approval(Status::Approvable, &mut approvals, &reviewers, AUTHOR, &AUTHOR, 1);
        assert_eq!(err, Err(LogicError::SelfApproval));
        assert!(approvals.is_empty());
        let s = apply_approval(Status::Approvable, &mut approvals, &reviewers, REVIEWER_A, &AUTHOR, 1);
        assert_eq!(s, Ok(Status::Approved));
    }

    const BASE: [u8; 32] = [0xB0; 32];
    const OTHER_BASE: [u8; 32] = [0xB1; 32];

    #[test]
    fn bounty_needs_an_amount() {
        assert_eq!(validate_bounty(0), Err(LogicError::InvalidAmount));
        assert_eq!(validate_bounty(1), Ok(()));
    }

    #[test]
    fn bounty_pays_only_an_approved_candidate() {
        assert_eq!(check_bounty_claim(true, &BASE, &BASE, Status::Approved), Ok(()));
        for status in [Status::Blocked, Status::Approvable] {
            assert_eq!(
                check_bounty_claim(true, &BASE, &BASE, status),
                Err(LogicError::NotApproved)
            );
        }
    }

    #[test]
    fn bounty_rejects_work_on_another_base() {
        assert_eq!(
            check_bounty_claim(true, &BASE, &OTHER_BASE, Status::Approved),
            Err(LogicError::BaseMismatch)
        );
    }

    #[test]
    fn closed_bounty_pays_nothing_more() {
        assert_eq!(
            check_bounty_claim(false, &BASE, &BASE, Status::Approved),
            Err(LogicError::BountyClosed)
        );
        assert_eq!(check_bounty_refund(false, 10, 5), Err(LogicError::BountyClosed));
    }

    #[test]
    fn refund_waits_for_the_deadline() {
        assert_eq!(check_bounty_refund(true, 4, 5), Err(LogicError::BountyNotExpired));
        assert_eq!(check_bounty_refund(true, 5, 5), Ok(()));
    }
}
