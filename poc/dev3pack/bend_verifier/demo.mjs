import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { createChecker, sha256 } from './checker.mjs';
import { attest, files, lawsDigest, publicId, readRegular, replay, signSubmission, verifyReceipt } from './protocol.mjs';

const root = dirname(fileURLToPath(import.meta.url));
const { values } = parseArgs({ options: {
  bend: { type: 'string' }, bendtt: { type: 'string' }, 'bend-entry': { type: 'string' },
  out: { type: 'string' }, 'litesvm-test': { type: 'string' },
} });
assert(values.bend && values.bendtt && values.out, 'Usage: node demo.mjs --bend BEND --bendtt BENDTT --out NEW_DIR [--bend-entry MAIN] [--litesvm-test TEST]');

const out = resolve(values.out);
const checkerOptions = { bend: resolve(values.bend), bendtt: resolve(values.bendtt), bendEntry: values['bend-entry'] && resolve(values['bend-entry']) };
const checker = createChecker(checkerOptions);
const artifacts = Object.fromEntries(files.map((name) => [name, readRegular(join(root, 'fixtures', name))]));
const author = generateKeyPairSync('ed25519');
const verifier = generateKeyPairSync('ed25519');
const policy = {
  network: 'litesvm', program: 'J4yy55LisaE1tdVpVib57K43cr7mHzb95KBkgk4izt8N',
  bounty: randomBytes(32).toString('hex'), lawsDigest: lawsDigest(artifacts), checkerDigest: checker.digest,
  verifier: publicId(verifier.publicKey),
};
const bundle = { artifacts, submission: signSubmission(policy, artifacts, author.privateKey) };
const receipt = attest(policy, bundle, checker, verifier.privateKey);
const checked = replay(policy, bundle, checker);
verifyReceipt(policy, checked, receipt);

const source = artifacts['CANDIDATE.bend'].toString('utf8');
const mutation = source.replace('D.minimum(upper, target)', 'D.maximum(upper, target)');
assert.notEqual(source, mutation, 'Expected candidate mutation');
const changed = { ...artifacts, 'CANDIDATE.bend': Buffer.from(mutation) };
assert.throws(() => replay(policy, { ...bundle, artifacts: changed }, checker), /do not match the signed submission/);
const rejected = { artifacts: changed, submission: signSubmission(policy, changed, author.privateKey) };
assert.throws(() => attest(policy, rejected, checker, verifier.privateKey), (error) => {
  return /SOME PROOFS FAIL/.test(`${error.diagnostics ?? ''}\n${error.message}`);
});
assert.throws(() => attest(policy, bundle, checker, author.privateKey), /not the authorized verifier/);

mkdirSync(out);
const bundleDir = join(out, 'bundle');
mkdirSync(bundleDir);
for (const name of files) writeFileSync(join(bundleDir, name), artifacts[name], { flag: 'wx' });
function writeJson(path, value) {
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, { flag: 'wx' });
}
writeJson(join(bundleDir, 'submission.json'), bundle.submission);
const policyFile = join(out, 'bounty-policy.json');
const receiptFile = join(out, 'receipt.json');
writeJson(policyFile, policy);
writeJson(receiptFile, receipt);

const args = ['replay', '--policy', policyFile, '--bundle', bundleDir, '--receipt', receiptFile,
  '--bend', checkerOptions.bend, '--bendtt', checkerOptions.bendtt];
if (checkerOptions.bendEntry) args.push('--bend-entry', checkerOptions.bendEntry);
function runReplay() {
  const result = spawnSync(process.execPath, [join(root, 'verify.mjs'), ...args], { encoding: 'utf8', timeout: 120_000 });
  assert.equal(result.status, 0, result.error?.message ?? result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), checked);
  return result.stdout;
}
assert.equal(runReplay(), runReplay(), 'Separate keyless replay processes must agree byte for byte');

const evidence = {
  policy, submission: bundle.submission, receipt, checked,
  replay: 'Two independent CLI processes returned the same verdict and digests without a signing key.',
  rejected: ['different candidate bytes', 'signed but invalid candidate proof', 'wrong verifier key'],
  rejectedCandidateDigest: rejected.submission.candidateDigest,
};
if (values['litesvm-test']) {
  const keyHex = (key, field) => Buffer.from(key.export({ format: 'jwk' })[field], 'base64url').toString('hex');
  const result = spawnSync(resolve(values['litesvm-test']), ['--ignored', '--exact', '--nocapture', 'pay_bend_verified_submission'], {
    encoding: 'utf8', timeout: 120_000,
    input: `${keyHex(author.privateKey, 'd')}\n${keyHex(verifier.privateKey, 'd')}\n`,
    env: { ...process.env,
      BEND_ESCROW_AUTHOR: keyHex(author.publicKey, 'x'), BEND_ESCROW_VERIFIER: keyHex(verifier.publicKey, 'x'),
      BEND_ESCROW_PROGRAM: policy.program, BEND_ESCROW_BOUNTY_ID: policy.bounty,
      BEND_ESCROW_LAWS: policy.lawsDigest, BEND_ESCROW_CHECKER: policy.checkerDigest,
      BEND_ESCROW_CANDIDATE: bundle.submission.candidateDigest, BEND_ESCROW_PROOF: bundle.submission.proofDigest,
      BEND_ESCROW_REJECTED_CANDIDATE: rejected.submission.candidateDigest,
    },
  });
  const log = [result.stdout, result.stderr].filter(Boolean).join('\n').trim();
  assert.equal(result.status, 0, result.error?.message ?? log);
  assert.match(log, /1 passed; 0 failed/);
  assert.match(log, /BEND-REJECTED CODE/);
  assert.match(log, /VERIFIED SUBMISSION\s+2000000000 lamports paid/);
  assert.match(log, /REPLAYED CLAIM\s+rejected/);
  assert.equal(log.match(/^LITESVM PAYOUT SIGNATURE /gm)?.length, 1);
  evidence.litesvm = { programDigest: sha256(readRegular(join(root, 'escrow/target/deploy/speed_limiter_escrow.so'), 32 * 1024 * 1024)), log };
  console.log(log);
}
writeJson(join(out, 'evidence.json'), evidence);
console.log(`Exact signed delivery ${checked.submissionDigest} replayed twice. Evidence: ${out}`);
