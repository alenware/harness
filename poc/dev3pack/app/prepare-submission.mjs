import { readFileSync, statSync, writeFileSync } from "node:fs";

const [target, candidatePath, proofPath, outputPath] = process.argv.slice(2);
const origin = "https://lawbounties.th3nolo.com";
const alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
const limit = 128 * 1024;

function readArtifact(path) {
  const info = statSync(path);
  if (!info.isFile() || !info.size || info.size > limit) throw new Error(`${path} must be a file of 1 byte to 128 KiB.`);
  const bytes = readFileSync(path);
  if (bytes.length !== info.size) throw new Error(`${path} changed while it was read.`);
  return bytes.toString("base64");
}

try {
  if (process.argv.length !== 6) throw new Error("Usage: node prepare-submission.mjs <bounty-link-or-address> <candidate.bend> <proof.bend> <output.json>");
  let bounty = target;
  if (target.startsWith("http")) {
    const url = new URL(target);
    const match = /^#\/devnet\/([1-9A-HJ-NP-Za-km-z]+)(?:\?|$)/.exec(url.hash);
    if (url.origin !== origin || !match) throw new Error("Use a LawBounty Devnet bounty link.");
    bounty = match[1];
  }
  if (!/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(bounty)) throw new Error("Use a Solana bounty address.");
  let key = 0n;
  for (const char of bounty) key = 58n * key + BigInt(alphabet.indexOf(char));
  const leadingZeros = /^1*/.exec(bounty)[0].length;
  const keyBytes = key === 0n ? 0 : Math.ceil(key.toString(16).length / 2);
  if (leadingZeros + keyBytes !== 32) throw new Error("Use a 32-byte Solana bounty address.");
  const data = { format:"lawbounty-bend-submission/v1", network:"devnet",
    program:"3FQMnB4LHxqPQPd53bpsUQo8gNgdZ9Ea8NjJ4CTA56cQ", bounty,
    candidate:readArtifact(candidatePath), proof:readArtifact(proofPath) };
  writeFileSync(outputPath, JSON.stringify(data, null, 2) + "\n", {flag:"wx"});
  console.log(`Prepared ${outputPath} for ${origin}/#/devnet/${bounty}`);
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
