use {
    anchor_lang::solana_program::instruction::{AccountMeta, Instruction},
    dispute_compute_probe::{
        DISPUTE_ID, INLINE_ORACLE, INLINE_PLANTED, ORACLE_ID, PLANTED_ID, SHORT_ID, SILENT_ID,
        VIA_CPI,
    },
    litesvm::LiteSVM,
    solana_compute_budget_interface::ComputeBudgetInstruction,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const COMPUTE_LIMIT: u32 = 200_000;
const WITNESS: [u8; 20] = [
    1, 0, 16, 0, // version, rule index, input length
    0, 0, 0, 0, // current = 0
    254, 255, 255, 255, // target = -2
    1, 0, 0, 0, // max_speed = 1
    1, 0, 0, 0, // max_step = 1
];

#[test]
fn measure_dispute_compute() {
    let mut svm = LiteSVM::new();
    let binary = include_bytes!("../../../target/deploy/dispute_compute_probe.so");
    for program_id in [DISPUTE_ID, PLANTED_ID, ORACLE_ID, SILENT_ID, SHORT_ID] {
        svm.add_program(program_id, binary).unwrap();
    }
    let payer = Keypair::new();
    svm.airdrop(&payer.pubkey(), 1_000_000_000).unwrap();

    let planted_result = [2, 0, 1, 0, 0, 0];
    let oracle_result = [1, 0, 255, 255, 255, 255];
    // CONTRACT.md sections 3 and 7: malformed output is rejected, which violates the rule
    // on a valid input.
    let malformed_result = [2, 1, 0, 0, 0, 0];
    let cases = [
        ("inline planted", INLINE_PLANTED, None, planted_result),
        ("inline oracle", INLINE_ORACLE, None, oracle_result),
        ("CPI planted", VIA_CPI, Some(PLANTED_ID), planted_result),
        ("CPI oracle", VIA_CPI, Some(ORACLE_ID), oracle_result),
        ("CPI no return data", VIA_CPI, Some(SILENT_ID), malformed_result),
        ("CPI short return data", VIA_CPI, Some(SHORT_ID), malformed_result),
    ];
    for (name, mode, candidate, expected_result) in cases {
        let accounts = candidate
            .map(|program_id| AccountMeta::new_readonly(program_id, false))
            .into_iter()
            .collect();
        let mut data = vec![mode];
        data.extend_from_slice(&WITNESS);
        let instructions = [
            ComputeBudgetInstruction::set_compute_unit_limit(COMPUTE_LIMIT),
            Instruction::new_with_bytes(DISPUTE_ID, &data, accounts),
        ];
        let message = Message::new_with_blockhash(
            &instructions,
            Some(&payer.pubkey()),
            &svm.latest_blockhash(),
        );
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), &[&payer]).unwrap();

        let measurement = svm
            .simulate_transaction(transaction)
            .unwrap_or_else(|error| panic!("{name} failed: {error:?}"));
        assert_eq!(
            measurement.meta.return_data.program_id, DISPUTE_ID,
            "{name}"
        );
        assert_eq!(measurement.meta.return_data.data, expected_result, "{name}");
        let consumed = measurement.meta.compute_units_consumed;
        assert!(
            (1..=u64::from(COMPUTE_LIMIT)).contains(&consumed),
            "{name}: {consumed} CU"
        );
        println!("{name}: {consumed} / {COMPUTE_LIMIT} CU");
    }
}
