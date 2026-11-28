// Minimal client for harness_attest.
//
// Usage (after `npm install && npm run build`):
//   node dist/attest.js init-policy <evidence.json> <runner_pubkey> <reviewer_pubkey>
//   node dist/attest.js attest      <evidence.json> <author_pubkey>
//   node dist/attest.js approve     <evidence.json>
//   node dist/attest.js verify      <evidence.json>
//
// Environment:
//   RPC_URL           default http://127.0.0.1:8899
//   KEYPAIR           signer keypair file, default ~/.config/solana/id.json
//   POLICY_AUTHORITY  pubkey that created the policy, default = signer
//
// evidence.json: candidate_digest, base_digest, policy_id (64-hex strings),
// gates_passed_mask, blocking_findings (ints). report_hash is read from the
// sibling file evidence.sha256 (first 64-hex token).

import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { AnchorProvider, Program, Wallet, Idl } from "@anchor-lang/core";
import { Connection, Keypair, PublicKey } from "@solana/web3.js";

const idl = JSON.parse(
  fs.readFileSync(path.join(__dirname, "..", "idl", "harness_attest.json"), "utf8"),
) as Idl;

type Evidence = {
  candidate_digest: string;
  base_digest: string;
  policy_id: string;
  gates_passed_mask: number;
  blocking_findings: number;
};

function hex32(value: string, field: string): number[] {
  if (!/^[0-9a-fA-F]{64}$/.test(value)) {
    throw new Error(`${field} must be 64 hex characters`);
  }
  return Array.from(Buffer.from(value, "hex"));
}

function loadEvidence(file: string) {
  const ev = JSON.parse(fs.readFileSync(file, "utf8")) as Evidence;
  const shaFile = path.join(path.dirname(file), "evidence.sha256");
  const reportHex = fs.readFileSync(shaFile, "utf8").trim().split(/\s+/)[0];
  return {
    candidate: hex32(ev.candidate_digest, "candidate_digest"),
    base: hex32(ev.base_digest, "base_digest"),
    policyId: hex32(ev.policy_id, "policy_id"),
    report: hex32(reportHex, "report_hash"),
    mask: ev.gates_passed_mask,
    blocking: ev.blocking_findings,
  };
}

function loadKeypair(): Keypair {
  const file = process.env.KEYPAIR ?? path.join(os.homedir(), ".config", "solana", "id.json");
  const secret = JSON.parse(fs.readFileSync(file, "utf8")) as number[];
  return Keypair.fromSecretKey(Uint8Array.from(secret));
}

async function main() {
  const [cmd, evidenceFile, ...rest] = process.argv.slice(2);
  if (!cmd || !evidenceFile) {
    throw new Error("usage: attest.js <init-policy|attest|approve|verify> <evidence.json> ...");
  }
  const signer = loadKeypair();
  const connection = new Connection(process.env.RPC_URL ?? "http://127.0.0.1:8899", "confirmed");
  const provider = new AnchorProvider(connection, new Wallet(signer), { commitment: "confirmed" });
  const program = new Program(idl, provider);
  const ev = loadEvidence(evidenceFile);

  const authority = new PublicKey(process.env.POLICY_AUTHORITY ?? signer.publicKey.toBase58());
  const [policy] = PublicKey.findProgramAddressSync(
    [Buffer.from("policy"), authority.toBuffer(), Buffer.from(ev.policyId)],
    program.programId,
  );
  const [attestation] = PublicKey.findProgramAddressSync(
    [Buffer.from("attestation"), policy.toBuffer(), Buffer.from(ev.candidate)],
    program.programId,
  );

  switch (cmd) {
    case "init-policy": {
      const [runner, reviewer] = rest.map((k) => new PublicKey(k));
      const sig = await program.methods
        .initPolicy(ev.policyId, 0b11111, 1, [runner], [reviewer])
        .accountsPartial({ authority: signer.publicKey, policy })
        .rpc();
      console.log(`init_policy ok policy=${policy.toBase58()} tx=${sig}`);
      break;
    }
    case "attest": {
      // The author is who wrote the candidate; the program never lets them approve it.
      if (!rest[0]) throw new Error("usage: attest.js attest <evidence.json> <author_pubkey>");
      const author = new PublicKey(rest[0]);
      const sig = await program.methods
        .attest(ev.candidate, ev.base, ev.report, ev.mask, ev.blocking, author)
        .accountsPartial({ runner: signer.publicKey, policy, attestation })
        .rpc();
      const acc = await (program.account as any).attestation.fetch(attestation);
      console.log(`attest ok status=${Object.keys(acc.status)[0]} tx=${sig}`);
      break;
    }
    case "approve": {
      const sig = await program.methods
        .approve(ev.candidate)
        .accountsPartial({ reviewer: signer.publicKey, policy, attestation })
        .rpc();
      const acc = await (program.account as any).attestation.fetch(attestation);
      console.log(`approve ok status=${Object.keys(acc.status)[0]} tx=${sig}`);
      break;
    }
    case "verify": {
      // Path 1: derive the PDA from the presented digest. No account = not approved.
      const acc = await (program.account as any).attestation.fetchNullable(attestation);
      if (acc === null) {
        console.log("NOT APPROVED: no attestation for this digest under this policy");
        process.exitCode = 1;
        return;
      }
      // Path 2: run the on-chain check (simulated, no fee, no state change).
      try {
        await program.methods
          .verify(ev.candidate)
          .accountsPartial({ policy, attestation })
          .simulate();
        console.log(`APPROVED attestation=${attestation.toBase58()}`);
      } catch (e) {
        console.log(`NOT APPROVED: ${(e as Error).message}`);
        process.exitCode = 1;
      }
      break;
    }
    default:
      throw new Error(`unknown command ${cmd}`);
  }
}

main().catch((e) => {
  console.error(e instanceof Error ? e.message : e);
  process.exit(1);
});
