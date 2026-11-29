//! Phase 0 fixture for measuring a speed-limiter dispute with and without CPI.
//! LiteSVM loads this binary under three IDs so both paths use the same logic.

use anchor_lang::{
    prelude::{AccountInfo, ProgramError, Pubkey},
    solana_program::{
        entrypoint::{entrypoint, ProgramResult},
        instruction::Instruction,
        program::{get_return_data, invoke, set_return_data},
    },
};

entrypoint!(process_instruction);

pub const DISPUTE_ID: Pubkey = Pubkey::new_from_array([41; 32]);
pub const PLANTED_ID: Pubkey = Pubkey::new_from_array([42; 32]);
pub const ORACLE_ID: Pubkey = Pubkey::new_from_array([43; 32]);

pub const INLINE_PLANTED: u8 = 0;
pub const INLINE_ORACLE: u8 = 1;
pub const VIA_CPI: u8 = 2;

fn process_instruction(
    program_id: &Pubkey,
    accounts: &[AccountInfo],
    data: &[u8],
) -> ProgramResult {
    if *program_id == PLANTED_ID || *program_id == ORACLE_ID {
        let output = limit_speed(decode_input(data)?, *program_id == PLANTED_ID);
        set_return_data(&output);
        return Ok(());
    }

    // A probe-only mode byte precedes version 1, rule 0, and the declared input length.
    let [mode, 1, 0, 16, 0, input @ ..] = data else {
        return Err(ProgramError::InvalidInstructionData);
    };
    let speeds = decode_input(input)?;
    let output = match *mode {
        INLINE_PLANTED => limit_speed(speeds, true),
        INLINE_ORACLE => limit_speed(speeds, false),
        VIA_CPI => {
            let [candidate] = accounts else {
                return Err(ProgramError::NotEnoughAccountKeys);
            };
            call_candidate(candidate, input)?
        }
        _ => return Err(ProgramError::InvalidInstructionData),
    };

    let mut result = [0; 6];
    result[0] = rule_outcome(speeds, output);
    result[1..].copy_from_slice(&output);
    set_return_data(&result);
    Ok(())
}

fn call_candidate(candidate: &AccountInfo, input: &[u8]) -> Result<[u8; 5], ProgramError> {
    if !candidate.executable || (*candidate.key != PLANTED_ID && *candidate.key != ORACLE_ID) {
        return Err(ProgramError::IncorrectProgramId);
    }
    let instruction = Instruction::new_with_bytes(*candidate.key, input, vec![]);
    invoke(&instruction, core::slice::from_ref(candidate))?;
    let (program_id, output) = get_return_data().ok_or(ProgramError::InvalidAccountData)?;
    if program_id != *candidate.key {
        return Err(ProgramError::IncorrectProgramId);
    }
    output
        .try_into()
        .map_err(|_| ProgramError::InvalidAccountData)
}

fn decode_input(input: &[u8]) -> Result<[i64; 4], ProgramError> {
    if input.len() != 16 {
        return Err(ProgramError::InvalidInstructionData);
    }

    let mut values = [0; 4];
    for (value, chunk) in values.iter_mut().zip(input.chunks_exact(4)) {
        let bytes = chunk
            .try_into()
            .map_err(|_| ProgramError::InvalidInstructionData)?;
        *value = i64::from(i32::from_le_bytes(bytes));
    }
    Ok(values)
}

fn valid_input([current, _, max_speed, max_step]: [i64; 4]) -> bool {
    max_speed > 0 && max_step > 0 && current.abs() <= max_speed
}

fn limit_speed(speeds: [i64; 4], planted: bool) -> [u8; 5] {
    if !valid_input(speeds) {
        return [1, 0, 0, 0, 0];
    }

    let [current, target, max_speed, max_step] = speeds;
    let desired = if planted && target.abs() > max_speed {
        // The planted fixture loses the sign when clamping an over-limit target.
        max_speed
    } else {
        target.clamp(-max_speed, max_speed)
    };
    let command = current + (desired - current).clamp(-max_step, max_step);
    let mut output = [0; 5];
    output[1..].copy_from_slice(&(command as i32).to_le_bytes());
    output
}

fn rule_outcome(speeds: [i64; 4], [tag, b0, b1, b2, b3]: [u8; 5]) -> u8 {
    if !valid_input(speeds) {
        return 0; // NotApplicable
    }
    let [current, target, _, _] = speeds;
    let result = i64::from(i32::from_le_bytes([b0, b1, b2, b3]));
    let moves_away =
        (target <= current && result > current) || (target >= current && result < current);
    if tag != 0 || moves_away {
        2
    } else {
        1
    } // Violated or Holds
}
