use anchor_lang::{
    compat::solana_instructions_sysvar,
    error::ERROR_CODE_OFFSET,
    prelude::Pubkey,
    solana_program::{instruction::Instruction, system_instruction},
    system_program, AccountDeserialize, InstructionData, ToAccountMetas,
};
use litesvm::LiteSVM;
use solana_keypair::Keypair;
use solana_message::{Message, VersionedMessage};
use solana_signer::Signer;
use solana_transaction::versioned::VersionedTransaction;
use speed_limiter_escrow::{
    accounts, instruction, Bounty, BountyState, EscrowError, ReceiptMessage, ED25519_PROGRAM_ID,
};
use std::io::Read;

const BOUNTY_ID: [u8; 32] = [1; 32];
const PAYOUT: u64 = 2_000_000_000;
const DEADLINE: u64 = 500;
const ELF: &[u8] = include_bytes!("../target/deploy/speed_limiter_escrow.so");
type VerifierSignature = (Pubkey, [u8; 64]);

struct Scenario {
    svm: LiteSVM,
    funder: Keypair,
    author: Keypair,
    relayer: Keypair,
    verifier: Pubkey,
    second_signature: VerifierSignature,
    bounty: Pubkey,
    submission: Pubkey,
    receipt: ReceiptMessage,
}

impl Scenario {
    fn open_and_submit(
        funder: Keypair,
        author: Keypair,
        verifier: Pubkey,
        receipt: ReceiptMessage,
    ) -> Self {
        let second = Keypair::new();
        let message = receipt.signing_bytes().unwrap();
        let signature = (second.pubkey(), second.sign_message(&message).into());
        Self::open_with_second_signature(funder, author, verifier, receipt, signature)
    }

    fn open_with_second_signature(
        funder: Keypair,
        author: Keypair,
        verifier: Pubkey,
        receipt: ReceiptMessage,
        second_signature: VerifierSignature,
    ) -> Self {
        let mut svm = LiteSVM::new();
        assert!(
            svm.get_sigverify(),
            "the simulator must check transaction signatures"
        );
        let program = speed_limiter_escrow::id();
        assert_eq!(receipt.program, program);
        assert_eq!(receipt.funder, funder.pubkey());
        assert_eq!(receipt.author, author.pubkey());
        svm.add_program(program, ELF).unwrap();
        let relayer = Keypair::new();
        for signer in [&funder, &author, &relayer] {
            svm.airdrop(&signer.pubkey(), 10_000_000_000).unwrap();
        }

        let (bounty, _) = Pubkey::find_program_address(
            &[b"bounty", funder.pubkey().as_ref(), &receipt.bounty_id],
            &program,
        );
        send(
            &mut svm,
            &funder,
            vec![open_bounty(
                bounty,
                &receipt,
                [verifier, second_signature.0],
                2,
            )],
        )
        .expect("open bounty");
        let submission = submit(
            &mut svm,
            bounty,
            &author,
            receipt.candidate_digest,
            receipt.proof_digest,
        )
        .expect("author signs submission");
        Self {
            svm,
            funder,
            author,
            relayer,
            verifier,
            second_signature,
            bounty,
            submission,
            receipt,
        }
    }

    fn record(
        &mut self,
        submission: Pubkey,
        verifier: Pubkey,
        signature: [u8; 64],
        message: &[u8],
    ) -> Result<String, String> {
        let verify = ed25519(&[self.second_signature, (verifier, signature)], message);
        let record = self.record_instruction(submission);
        send(&mut self.svm, &self.relayer, vec![verify, record])
    }

    fn record_instruction(&self, submission: Pubkey) -> Instruction {
        escrow(
            instruction::RecordVerification {},
            accounts::RecordVerification {
                bounty: self.bounty,
                submission,
                instructions: solana_instructions_sysvar::ID,
            },
        )
    }

    fn claim(&mut self, submission: Pubkey, author: Pubkey) -> Result<String, String> {
        send(
            &mut self.svm,
            &self.relayer,
            vec![escrow(
                instruction::FinalizeAndPay {},
                accounts::FinalizeAndPay {
                    bounty: self.bounty,
                    submission,
                    author,
                },
            )],
        )
    }

    fn refund(&mut self) -> Result<String, String> {
        send(
            &mut self.svm,
            &self.funder,
            vec![escrow(
                instruction::Refund {},
                accounts::Refund {
                    bounty: self.bounty,
                    funder: self.funder.pubkey(),
                },
            )],
        )
    }

    fn balances(&self) -> (u64, u64) {
        (
            self.balance(&self.bounty),
            self.balance(&self.author.pubkey()),
        )
    }

    fn balance(&self, address: &Pubkey) -> u64 {
        self.svm.get_account(address).unwrap().lamports
    }

    fn state(&self) -> BountyState {
        let account = self.svm.get_account(&self.bounty).unwrap();
        Bounty::try_deserialize(&mut account.data.as_slice())
            .unwrap()
            .state
    }
}

fn escrow(data: impl InstructionData, accounts: impl ToAccountMetas) -> Instruction {
    Instruction::new_with_bytes(
        speed_limiter_escrow::id(),
        &data.data(),
        accounts.to_account_metas(None),
    )
}

fn open_bounty(
    bounty: Pubkey,
    receipt: &ReceiptMessage,
    verifiers: [Pubkey; 2],
    threshold: u8,
) -> Instruction {
    escrow(
        instruction::Open {
            bounty_id: receipt.bounty_id,
            policy_digest: receipt.policy_digest,
            law_digest: receipt.law_digest,
            checker_digest: receipt.checker_digest,
            verifiers,
            threshold,
            deadline_slot: receipt.deadline_slot,
            amount: PAYOUT,
        },
        accounts::Open {
            bounty,
            funder: receipt.funder,
            system_program: system_program::ID,
        },
    )
}

fn ed25519(signatures: &[VerifierSignature], message: &[u8]) -> Instruction {
    let count = signatures.len() as u16;
    let header_size = 2 + 14 * count;
    let message_offset = header_size + 96 * count;
    let mut data = vec![count as u8, 0];
    for i in 0..count {
        let public_key_offset = header_size + 96 * i;
        for field in [
            public_key_offset + 32,
            u16::MAX,
            public_key_offset,
            u16::MAX,
            message_offset,
            message.len() as u16,
            u16::MAX,
        ] {
            data.extend_from_slice(&field.to_le_bytes());
        }
    }
    for (verifier, signature) in signatures {
        data.extend_from_slice(verifier.as_ref());
        data.extend_from_slice(signature);
    }
    data.extend_from_slice(message);
    Instruction::new_with_bytes(ED25519_PROGRAM_ID, &data, vec![])
}

fn submit(
    svm: &mut LiteSVM,
    bounty: Pubkey,
    author: &Keypair,
    candidate: [u8; 32],
    proof: [u8; 32],
) -> Result<Pubkey, String> {
    let (submission, _) = Pubkey::find_program_address(
        &[
            b"submission",
            bounty.as_ref(),
            author.pubkey().as_ref(),
            &candidate,
            &proof,
        ],
        &speed_limiter_escrow::id(),
    );
    send(
        svm,
        author,
        vec![escrow(
            instruction::Submit {
                candidate_digest: candidate,
                proof_digest: proof,
            },
            accounts::Submit {
                author: author.pubkey(),
                bounty,
                submission,
                system_program: system_program::ID,
            },
        )],
    )?;
    Ok(submission)
}

fn send(
    svm: &mut LiteSVM,
    payer: &Keypair,
    instructions: Vec<Instruction>,
) -> Result<String, String> {
    let message = Message::new_with_blockhash(
        &instructions,
        Some(&payer.pubkey()),
        &svm.latest_blockhash(),
    );
    let transaction =
        VersionedTransaction::try_new(VersionedMessage::Legacy(message), &[payer]).unwrap();
    let signature = transaction.signatures[0].to_string();
    let result = svm.send_transaction(transaction);
    svm.expire_blockhash();
    result
        .map(|_| signature)
        .map_err(|failure| format!("{:?}\n{}", failure.err, failure.meta.logs.join("\n")))
}

fn rejected(outcome: Result<String, String>, expected: EscrowError) {
    let error = outcome.expect_err("the program must reject this instruction");
    let code = ERROR_CODE_OFFSET + expected as u32;
    assert!(error.contains(&format!("Custom({code})")), "{error}");
}

fn synthetic(funder: &Keypair, author: &Keypair) -> ReceiptMessage {
    ReceiptMessage {
        program: speed_limiter_escrow::id(),
        funder: funder.pubkey(),
        bounty_id: BOUNTY_ID,
        policy_digest: [6; 32],
        author: author.pubkey(),
        law_digest: [2; 32],
        checker_digest: [3; 32],
        candidate_digest: [4; 32],
        proof_digest: [5; 32],
        deadline_slot: DEADLINE,
    }
}

fn assert_payout(
    mut demo: Scenario,
    signature: [u8; 64],
    message: &[u8],
    discarded_candidate: [u8; 32],
) {
    assert_eq!(message, demo.receipt.signing_bytes().unwrap());
    let author = demo.author.pubkey();
    let verifier = demo.verifier;
    let original = demo.submission;
    let bounty = demo.bounty;
    let proof = demo.receipt.proof_digest;
    let swapped = submit(
        &mut demo.svm,
        bounty,
        &demo.author,
        discarded_candidate,
        proof,
    )
    .unwrap();
    let other_author = submit(
        &mut demo.svm,
        bounty,
        &demo.relayer,
        demo.receipt.candidate_digest,
        proof,
    )
    .unwrap();
    let revised_proof = submit(
        &mut demo.svm,
        bounty,
        &demo.author,
        demo.receipt.candidate_digest,
        [19; 32],
    )
    .unwrap();
    assert_ne!(revised_proof, original);
    let locked = demo.balances();

    rejected(
        demo.claim(original, author),
        EscrowError::MissingVerification,
    );
    let record = demo.record_instruction(original);
    rejected(
        send(&mut demo.svm, &demo.relayer, vec![record.clone()]),
        EscrowError::MissingEd25519Instruction,
    );
    let signed = (verifier, signature);
    let outsider = Keypair::new();
    let unauthorized = (outsider.pubkey(), outsider.sign_message(message).into());
    for (signatures, error) in [
        (&[signed][..], EscrowError::InvalidEd25519Instruction),
        (&[signed, unauthorized][..], EscrowError::WrongVerifier),
        (&[signed, signed][..], EscrowError::DuplicateVerifier),
        (
            &[signed, demo.second_signature, unauthorized][..],
            EscrowError::InvalidEd25519Instruction,
        ),
    ] {
        let verify = ed25519(signatures, message);
        rejected(
            send(&mut demo.svm, &demo.relayer, vec![verify, record.clone()]),
            error,
        );
        assert!(demo.state() == BountyState::Open);
        assert_eq!(demo.balances(), locked);
    }
    println!("THRESHOLD CHECKS       rejected one signature, three signatures, unauthorized and duplicate signers");
    for target in [swapped, other_author, revised_proof] {
        rejected(
            demo.record(target, verifier, signature, message),
            EscrowError::ReceiptMismatch,
        );
        assert_eq!(demo.balances(), locked);
    }
    println!("BEND-REJECTED CODE    rejected swapped code, distinct author, and different proof");
    let mut forged = signature;
    forged[0] ^= 1;
    assert!(demo.record(original, verifier, forged, message).is_err());
    assert!(demo.state() == BountyState::Open);
    assert_eq!(demo.balances(), locked);

    assert_ne!(demo.relayer.pubkey(), verifier);
    assert_ne!(demo.relayer.pubkey(), demo.second_signature.0);
    let record_signature = demo
        .record(original, verifier, signature, message)
        .expect("permissionless receipt relay");
    println!(
        "RECEIPT RELAYED       {} by {}",
        record_signature,
        demo.relayer.pubkey()
    );
    assert!(demo.state() == BountyState::Verified);
    rejected(
        demo.record(original, verifier, signature, message),
        EscrowError::BountyClosed,
    );
    assert!(demo.state() == BountyState::Verified);
    assert_eq!(demo.balances(), locked);
    let wrong_author = demo.relayer.pubkey();
    assert!(demo.claim(original, wrong_author).is_err());
    demo.svm.warp_to_slot(demo.receipt.deadline_slot);
    rejected(demo.refund(), EscrowError::BountyClosed);

    let payout = demo.claim(original, author).unwrap();
    let paid = (locked.0 - PAYOUT, locked.1 + PAYOUT);
    assert_eq!(demo.balances(), paid);
    assert!(demo.state() == BountyState::Paid);
    println!("VERIFIED SUBMISSION   {PAYOUT} lamports paid to {author}; {locked:?} -> {paid:?}");
    println!("LITESVM PAYOUT SIGNATURE {payout}");
    rejected(demo.claim(original, author), EscrowError::AlreadyPaid);
    assert_eq!(demo.balances(), paid);
    println!("REPLAYED CLAIM         rejected; escrow and author balances unchanged");
}

#[test]
fn open_rejects_duplicate_verifiers_and_non_two_thresholds() {
    let funder = Keypair::new();
    let author = Keypair::new();
    let first = Keypair::new().pubkey();
    let second = Keypair::new().pubkey();
    let receipt = synthetic(&funder, &author);
    let mut svm = LiteSVM::new();
    svm.add_program(receipt.program, ELF).unwrap();
    svm.airdrop(&receipt.funder, 10_000_000_000).unwrap();
    let (bounty, _) = Pubkey::find_program_address(
        &[b"bounty", receipt.funder.as_ref(), &receipt.bounty_id],
        &receipt.program,
    );
    for (verifiers, threshold) in [
        ([first, first], 2),
        ([first, second], 1),
        ([first, second], 3),
    ] {
        rejected(
            send(
                &mut svm,
                &funder,
                vec![open_bounty(bounty, &receipt, verifiers, threshold)],
            ),
            EscrowError::InvalidVerifierPolicy,
        );
        assert!(svm.get_account(&bounty).is_none());
    }
}

#[test]
fn settlement_accepts_signatures_in_policy_order() {
    let funder = Keypair::new();
    let author = Keypair::new();
    let author_key = author.pubkey();
    let verifier = Keypair::new();
    let receipt = synthetic(&funder, &author);
    let message = receipt.signing_bytes().unwrap();
    let signed = (verifier.pubkey(), verifier.sign_message(&message).into());
    let mut demo = Scenario::open_and_submit(funder, author, verifier.pubkey(), receipt);
    let locked = demo.balances();
    let verify = ed25519(&[signed, demo.second_signature], &message);
    let record = demo.record_instruction(demo.submission);
    send(&mut demo.svm, &demo.relayer, vec![verify, record]).unwrap();
    assert!(demo.state() == BountyState::Verified);
    demo.claim(demo.submission, author_key).unwrap();
    assert_eq!(demo.balances(), (locked.0 - PAYOUT, locked.1 + PAYOUT));
    rejected(
        demo.claim(demo.submission, author_key),
        EscrowError::AlreadyPaid,
    );
    assert_eq!(demo.balances(), (locked.0 - PAYOUT, locked.1 + PAYOUT));
}

#[test]
fn settlement_checks_native_ed25519_and_binds_the_exact_submission() {
    let funder = Keypair::new();
    let author = Keypair::new();
    let verifier = Keypair::new();
    let receipt = synthetic(&funder, &author);
    let message = receipt.signing_bytes().unwrap();
    let signature: [u8; 64] = verifier.sign_message(&message).into();
    let mut demo = Scenario::open_and_submit(funder, author, verifier.pubkey(), receipt);
    let wrong = Keypair::new();
    rejected(
        demo.record(
            demo.submission,
            wrong.pubkey(),
            wrong.sign_message(&message).into(),
            &message,
        ),
        EscrowError::WrongVerifier,
    );
    assert_payout(demo, signature, &message, [21; 32]);
}

#[test]
fn record_requires_two_local_signatures_immediately_before_it() {
    let funder = Keypair::new();
    let author = Keypair::new();
    let verifier = Keypair::new();
    let second = Keypair::new();
    let receipt = synthetic(&funder, &author);
    let message = receipt.signing_bytes().unwrap();
    let signed = (verifier.pubkey(), verifier.sign_message(&message).into());
    let mut demo = Scenario::open_and_submit(funder, author, verifier.pubkey(), receipt);
    let record = demo.record_instruction(demo.submission);
    let locked = demo.balances();
    let two_signatures = ed25519(
        &[
            signed,
            (second.pubkey(), second.sign_message(&message).into()),
        ],
        &message,
    );
    rejected(
        send(
            &mut demo.svm,
            &demo.relayer,
            vec![two_signatures, record.clone()],
        ),
        EscrowError::WrongVerifier,
    );

    let canonical = ed25519(&[signed, demo.second_signature], &message);
    // An explicit index of zero still points to this precompile instruction.
    for index_offset in [4, 8, 14, 18, 22, 28] {
        let mut explicit_index = canonical.clone();
        explicit_index.data[index_offset..index_offset + 2].copy_from_slice(&0u16.to_le_bytes());
        rejected(
            send(
                &mut demo.svm,
                &demo.relayer,
                vec![explicit_index, record.clone()],
            ),
            EscrowError::InvalidEd25519Instruction,
        );
    }

    let intervening =
        system_instruction::transfer(&demo.relayer.pubkey(), &demo.author.pubkey(), 0);
    rejected(
        send(
            &mut demo.svm,
            &demo.relayer,
            vec![canonical, intervening, record],
        ),
        EscrowError::MissingEd25519Instruction,
    );
    assert!(demo.state() == BountyState::Open);
    assert_eq!(demo.balances(), locked);
}

#[test]
fn only_funder_refunds_expired_unverified_bounty_once() {
    let funder = Keypair::new();
    let author = Keypair::new();
    let verifier = Keypair::new();
    let receipt = synthetic(&funder, &author);
    let message = receipt.signing_bytes().unwrap();
    let signature: [u8; 64] = verifier.sign_message(&message).into();
    let mut demo = Scenario::open_and_submit(funder, author, verifier.pubkey(), receipt);
    let locked = demo.balances();
    rejected(demo.refund(), EscrowError::RefundTooEarly);
    demo.svm.warp_to_slot(DEADLINE);
    assert!(send(
        &mut demo.svm,
        &demo.relayer,
        vec![escrow(
            instruction::Refund {},
            accounts::Refund {
                bounty: demo.bounty,
                funder: demo.relayer.pubkey()
            }
        )],
    )
    .is_err());
    rejected(
        demo.record(demo.submission, verifier.pubkey(), signature, &message),
        EscrowError::BountyExpired,
    );
    assert_eq!(demo.balances(), locked);
    let funder_balance = demo.balance(&demo.funder.pubkey());
    demo.refund().unwrap();
    assert_eq!(demo.balances(), (locked.0 - PAYOUT, locked.1));
    assert_eq!(
        demo.balance(&demo.funder.pubkey()),
        funder_balance + PAYOUT - 5_000
    );
    assert!(demo.state() == BountyState::Refunded);
    rejected(demo.refund(), EscrowError::BountyClosed);
    assert_eq!(demo.balances(), (locked.0 - PAYOUT, locked.1));
}

fn parse_hex<const N: usize>(key: &str, hex: &str) -> [u8; N] {
    assert_eq!(hex.len(), N * 2, "{key} length");
    assert!(
        hex.bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)),
        "{key} requires lowercase hex"
    );
    std::array::from_fn(|i| u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).unwrap())
}

fn orchestration_value<const N: usize>(key: &str) -> [u8; N] {
    parse_hex(
        key,
        &std::env::var(key).unwrap_or_else(|_| panic!("required {key}")),
    )
}

#[test]
#[ignore = "must be run by the verifier orchestrator with a current successful Bend result"]
fn pay_bend_verified_submission() {
    let program = speed_limiter_escrow::id();
    assert_eq!(
        program.to_string(),
        std::env::var("BEND_ESCROW_PROGRAM").unwrap()
    );
    let mut keys = String::new();
    std::io::stdin()
        .lock()
        .read_to_string(&mut keys)
        .expect("ephemeral key input");
    let mut lines = keys.lines();
    let author =
        Keypair::new_from_array(parse_hex("author seed", lines.next().expect("author seed")));
    let funder =
        Keypair::new_from_array(parse_hex("funder seed", lines.next().expect("funder seed")));
    assert!(lines.next().is_none(), "unexpected verifier key input");
    assert_eq!(
        author.pubkey().to_bytes(),
        orchestration_value("BEND_ESCROW_AUTHOR")
    );
    let verifier = Pubkey::new_from_array(orchestration_value("BEND_ESCROW_VERIFIER_1"));
    let second_signature = (
        Pubkey::new_from_array(orchestration_value("BEND_ESCROW_VERIFIER_2")),
        orchestration_value("BEND_ESCROW_ED25519_SIGNATURE_2"),
    );
    let receipt = ReceiptMessage {
        program,
        funder: funder.pubkey(),
        bounty_id: orchestration_value("BEND_ESCROW_BOUNTY_ID"),
        policy_digest: orchestration_value("BEND_ESCROW_POLICY"),
        author: author.pubkey(),
        law_digest: orchestration_value("BEND_ESCROW_LAWS"),
        checker_digest: orchestration_value("BEND_ESCROW_CHECKER"),
        candidate_digest: orchestration_value("BEND_ESCROW_CANDIDATE"),
        proof_digest: orchestration_value("BEND_ESCROW_PROOF"),
        deadline_slot: std::env::var("BEND_ESCROW_DEADLINE")
            .unwrap()
            .parse()
            .unwrap(),
    };
    let message = std::env::var("BEND_ESCROW_ED25519_MESSAGE").unwrap();
    let rust_message = receipt.signing_bytes().unwrap();
    let rust_hex: String = rust_message
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    assert_eq!(
        message, rust_hex,
        "JavaScript and Borsh must produce identical receipt bytes"
    );
    println!("BEND AUTHOR {} | VERIFIER {}", author.pubkey(), verifier);
    let demo =
        Scenario::open_with_second_signature(funder, author, verifier, receipt, second_signature);
    assert_payout(
        demo,
        orchestration_value("BEND_ESCROW_ED25519_SIGNATURE_1"),
        &rust_message,
        orchestration_value("BEND_ESCROW_REJECTED_CANDIDATE"),
    );
}
