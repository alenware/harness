use anchor_lang::{
    error::ERROR_CODE_OFFSET,
    prelude::Pubkey,
    solana_program::instruction::{AccountMeta, Instruction},
    system_program, AccountDeserialize, InstructionData, ToAccountMetas,
};
use litesvm::LiteSVM;
use solana_keypair::Keypair;
use solana_message::{Message, VersionedMessage};
use solana_signer::Signer;
use solana_transaction::versioned::VersionedTransaction;
use speed_limiter_escrow::{accounts, instruction, Bounty, EscrowError, Receipt};
use std::io::Read;

const BOUNTY_ID: [u8; 32] = [1; 32];
const PAYOUT: u64 = 2_000_000_000;

struct Digests {
    laws: [u8; 32],
    checker: [u8; 32],
    candidate: [u8; 32],
    proof: [u8; 32],
}

struct Scenario {
    svm: LiteSVM,
    author: Keypair,
    verifier: Keypair,
    relayer: Keypair,
    receipt: Receipt,
}

impl Scenario {
    fn open_and_submit(
        digests: Digests,
        bounty_id: [u8; 32],
        author: Keypair,
        verifier: Keypair,
    ) -> Self {
        let mut svm = LiteSVM::new();
        assert!(
            svm.get_sigverify(),
            "the simulator must authenticate transaction signatures"
        );
        let elf = include_bytes!("../target/deploy/speed_limiter_escrow.so");
        let program = speed_limiter_escrow::id();
        svm.add_program(program, elf).unwrap();
        let funder = Keypair::new();
        let relayer = Keypair::new();
        for signer in [&funder, &verifier, &author, &relayer] {
            svm.airdrop(&signer.pubkey(), 10_000_000_000).unwrap();
        }
        let (bounty, _) = Pubkey::find_program_address(
            &[b"bounty", funder.pubkey().as_ref(), &bounty_id],
            &program,
        );
        let (submission, _) = Pubkey::find_program_address(
            &[
                b"submission",
                bounty.as_ref(),
                author.pubkey().as_ref(),
                &digests.candidate,
            ],
            &program,
        );
        send(
            &mut svm,
            &funder,
            instruction::Open {
                bounty_id,
                law_digest: digests.laws,
                checker_digest: digests.checker,
                verifier: verifier.pubkey(),
                amount: PAYOUT,
            },
            accounts::Open {
                bounty,
                funder: funder.pubkey(),
                system_program: system_program::ID,
            },
        )
        .expect("open bounty");
        send(
            &mut svm,
            &author,
            instruction::Submit {
                candidate_digest: digests.candidate,
                proof_digest: digests.proof,
            },
            accounts::Submit {
                author: author.pubkey(),
                bounty,
                submission,
                system_program: system_program::ID,
            },
        )
        .expect("author signs submission");
        let receipt = Receipt {
            bounty,
            submission,
            author: author.pubkey(),
            law_digest: digests.laws,
            checker_digest: digests.checker,
            candidate_digest: digests.candidate,
            proof_digest: digests.proof,
        };
        Self {
            svm,
            author,
            verifier,
            relayer,
            receipt,
        }
    }

    fn submit_mutant(&mut self, candidate_digest: [u8; 32]) -> Pubkey {
        let (submission, _) = Pubkey::find_program_address(
            &[
                b"submission",
                self.receipt.bounty.as_ref(),
                self.receipt.author.as_ref(),
                &candidate_digest,
            ],
            &speed_limiter_escrow::id(),
        );
        send(
            &mut self.svm,
            &self.author,
            instruction::Submit {
                candidate_digest,
                proof_digest: self.receipt.proof_digest,
            },
            accounts::Submit {
                author: self.receipt.author,
                bounty: self.receipt.bounty,
                submission,
                system_program: system_program::ID,
            },
        )
        .expect("same author signs mutated code with the original proof");
        submission
    }

    fn record(&mut self, receipt: Receipt, authorized: bool) -> Result<String, String> {
        self.record_for(self.receipt.submission, receipt, authorized)
    }

    fn record_for(
        &mut self,
        submission: Pubkey,
        receipt: Receipt,
        authorized: bool,
    ) -> Result<String, String> {
        let signer = if authorized {
            &self.verifier
        } else {
            &self.relayer
        };
        send(
            &mut self.svm,
            signer,
            instruction::RecordVerification { receipt },
            accounts::RecordVerification {
                verifier: signer.pubkey(),
                bounty: self.receipt.bounty,
                submission,
            },
        )
    }

    fn claim(&mut self) -> Result<String, String> {
        self.claim_to(self.receipt.author)
    }

    fn claim_to(&mut self, author: Pubkey) -> Result<String, String> {
        self.claim_from(self.receipt.submission, author)
    }

    fn claim_from(&mut self, submission: Pubkey, author: Pubkey) -> Result<String, String> {
        send(
            &mut self.svm,
            &self.relayer,
            instruction::FinalizeAndPay {},
            accounts::FinalizeAndPay {
                bounty: self.receipt.bounty,
                submission,
                author,
            },
        )
    }

    fn balances(&self) -> (u64, u64) {
        (
            self.svm.get_account(&self.receipt.bounty).unwrap().lamports,
            self.svm.get_account(&self.receipt.author).unwrap().lamports,
        )
    }

    fn is_paid(&self) -> bool {
        let account = self.svm.get_account(&self.receipt.bounty).unwrap();
        Bounty::try_deserialize(&mut account.data.as_slice())
            .unwrap()
            .paid
    }
}

fn send(
    svm: &mut LiteSVM,
    payer: &Keypair,
    data: impl InstructionData,
    accounts: impl ToAccountMetas,
) -> Result<String, String> {
    let metas: Vec<AccountMeta> = accounts.to_account_metas(None);
    let ix = Instruction::new_with_bytes(speed_limiter_escrow::id(), &data.data(), metas);
    let message =
        Message::new_with_blockhash(&[ix], Some(&payer.pubkey()), &svm.latest_blockhash());
    let transaction =
        VersionedTransaction::try_new(VersionedMessage::Legacy(message), &[payer]).unwrap();
    let signature = transaction.signatures[0].to_string();
    let result = svm.send_transaction(transaction);
    svm.expire_blockhash();
    result
        .map(|_| signature)
        .map_err(|failure| format!("{:?}", failure.err))
}

fn rejected(outcome: Result<String, String>, expected: EscrowError) {
    let error = outcome.expect_err("the program must reject this instruction");
    let code = ERROR_CODE_OFFSET + expected as u32;
    assert!(error.contains(&format!("Custom({code})")), "{error}");
}

fn assert_payout(mut demo: Scenario, rejected_candidate: Option<[u8; 32]>) {
    let mutant = rejected_candidate.map(|candidate| {
        assert_ne!(candidate, demo.receipt.candidate_digest);
        demo.submit_mutant(candidate)
    });
    let locked = demo.balances();

    rejected(demo.claim(), EscrowError::MissingVerification);
    assert_eq!(demo.balances(), locked);
    assert!(!demo.is_paid());
    println!("MISSING VERIFICATION  {locked:?} -> {:?}", demo.balances());

    if let Some(submission) = mutant {
        let author = demo.receipt.author;
        let original = demo.receipt.clone();
        rejected(
            demo.record_for(submission, original.clone(), true),
            EscrowError::ReceiptMismatch,
        );
        let wrong_code = Receipt {
            submission,
            ..original
        };
        rejected(
            demo.record_for(submission, wrong_code, true),
            EscrowError::ReceiptMismatch,
        );
        rejected(
            demo.claim_from(submission, author),
            EscrowError::MissingVerification,
        );
        assert_eq!(demo.balances(), locked);
        assert!(!demo.is_paid());
        println!(
            "BEND-REJECTED CODE    original proof and receipt cannot pay the mutated submission"
        );
    }

    let candidate = Receipt {
        candidate_digest: [241; 32],
        ..demo.receipt.clone()
    };
    let laws = Receipt {
        law_digest: [242; 32],
        ..demo.receipt.clone()
    };
    let proof = Receipt {
        proof_digest: [243; 32],
        ..demo.receipt.clone()
    };
    let bounty = Receipt {
        bounty: Pubkey::new_from_array([244; 32]),
        ..demo.receipt.clone()
    };
    let checker = Receipt {
        checker_digest: [245; 32],
        ..demo.receipt.clone()
    };
    let wrong_author = Receipt {
        author: demo.relayer.pubkey(),
        ..demo.receipt.clone()
    };
    for mismatch in [candidate, laws, proof, bounty, checker, wrong_author] {
        rejected(demo.record(mismatch, true), EscrowError::ReceiptMismatch);
        assert_eq!(demo.balances(), locked);
        assert!(!demo.is_paid());
    }
    println!("MISMATCHED RECEIPTS    rejected; escrow and author balances unchanged");

    rejected(
        demo.record(demo.receipt.clone(), false),
        EscrowError::WrongVerifier,
    );
    assert_eq!(demo.balances(), locked);
    rejected(demo.claim(), EscrowError::MissingVerification);

    demo.record(demo.receipt.clone(), true).unwrap();
    assert!(
        demo.claim_to(demo.relayer.pubkey()).is_err(),
        "an accepted receipt cannot redirect the payout"
    );
    assert_eq!(demo.balances(), locked);
    let signature = demo.claim().unwrap();
    let paid = (locked.0 - PAYOUT, locked.1 + PAYOUT);
    assert_eq!(demo.balances(), paid);
    assert!(demo.is_paid());
    println!(
        "VERIFIED SUBMISSION   {PAYOUT} lamports paid to {}; {locked:?} -> {paid:?}",
        demo.receipt.author
    );
    println!("LITESVM PAYOUT SIGNATURE {signature}");

    rejected(demo.claim(), EscrowError::AlreadyPaid);
    if let Some(submission) = mutant {
        rejected(
            demo.claim_from(submission, demo.receipt.author),
            EscrowError::AlreadyPaid,
        );
    }
    assert_eq!(demo.balances(), paid);
    println!("REPLAYED CLAIM         rejected; escrow and author balances unchanged");
}

#[test]
fn settlement_checks_authorized_receipt_and_binds_the_exact_submission() {
    let demo = Scenario::open_and_submit(
        Digests {
            laws: [2; 32],
            checker: [3; 32],
            candidate: [4; 32],
            proof: [5; 32],
        },
        BOUNTY_ID,
        Keypair::new(),
        Keypair::new(),
    );
    assert_payout(demo, None);
}

fn orchestration_value(key: &str) -> [u8; 32] {
    let hex = std::env::var(key).unwrap_or_else(|_| panic!("required {key}"));
    parse_hex(key, &hex)
}

fn parse_hex(key: &str, hex: &str) -> [u8; 32] {
    assert_eq!(hex.len(), 64, "{key} length");
    assert!(
        hex.bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)),
        "{key} requires lowercase hex"
    );
    std::array::from_fn(|i| u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).unwrap())
}

#[test]
#[ignore = "must be run by the verifier orchestrator with a current successful Bend result"]
fn pay_bend_verified_submission() {
    assert_eq!(
        speed_limiter_escrow::id().to_string(),
        std::env::var("BEND_ESCROW_PROGRAM").expect("expected program id")
    );
    let mut keys = String::new();
    std::io::stdin()
        .lock()
        .read_to_string(&mut keys)
        .expect("ephemeral key input");
    let mut lines = keys.lines();
    let author =
        Keypair::new_from_array(parse_hex("author seed", lines.next().expect("author seed")));
    let verifier = Keypair::new_from_array(parse_hex(
        "verifier seed",
        lines.next().expect("verifier seed"),
    ));
    assert!(lines.next().is_none(), "unexpected key input");
    assert_eq!(
        author.pubkey().to_bytes(),
        orchestration_value("BEND_ESCROW_AUTHOR")
    );
    assert_eq!(
        verifier.pubkey().to_bytes(),
        orchestration_value("BEND_ESCROW_VERIFIER")
    );
    println!(
        "BEND AUTHOR {} | VERIFIER {}",
        author.pubkey(),
        verifier.pubkey()
    );
    let demo = Scenario::open_and_submit(
        Digests {
            laws: orchestration_value("BEND_ESCROW_LAWS"),
            checker: orchestration_value("BEND_ESCROW_CHECKER"),
            candidate: orchestration_value("BEND_ESCROW_CANDIDATE"),
            proof: orchestration_value("BEND_ESCROW_PROOF"),
        },
        orchestration_value("BEND_ESCROW_BOUNTY_ID"),
        author,
        verifier,
    );
    assert_payout(
        demo,
        Some(orchestration_value("BEND_ESCROW_REJECTED_CANDIDATE")),
    );
}
