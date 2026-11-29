import { parseArgs } from 'node:util';
import { createChecker } from './checker.mjs';
import { attest, loadBundle, readJson, readSigningKey, replay, verifyReceipt } from './protocol.mjs';

function main() {
  const { positionals, values } = parseArgs({
    allowPositionals: true,
    options: {
      policy: { type: 'string' }, bundle: { type: 'string' }, bend: { type: 'string' },
      bendtt: { type: 'string' }, 'bend-entry': { type: 'string' },
      receipt: { type: 'string', multiple: true }, signer: { type: 'string' }, bubblewrap: { type: 'string' },
      'trusted-local-fixtures': { type: 'boolean' },
    },
  });
  const [action] = positionals;
  if (positionals.length !== 1 || !['replay', 'attest'].includes(action) || !values.policy || !values.bundle || !values.bend || !values.bendtt
      || (!values.bubblewrap && !values['trusted-local-fixtures'])
      || (action === 'attest' ? !values.signer || !values.bubblewrap || values.receipt || values['trusted-local-fixtures'] : values.signer)) {
    throw new Error('Usage: node verify.mjs replay|attest --policy FILE --bundle DIR --bend BEND --bendtt BENDTT [--bend-entry MAIN] --bubblewrap BWRAP [--receipt FIRST --receipt SECOND for replay | --signer FILE for attest]; replay may instead use --trusted-local-fixtures for known inputs');
  }
  if (values.receipt && values.receipt.length !== 2) {
    throw new Error('Replay requires exactly two --receipt files when checking signatures');
  }
  const policy = readJson(values.policy);
  const bundle = loadBundle(values.bundle);
  const checker = createChecker({
    bend: values.bend, bendtt: values.bendtt, bendEntry: values['bend-entry'], bubblewrap: values.bubblewrap,
  });
  if (action === 'attest') {
    return attest(policy, bundle, checker, () => readSigningKey(values.signer));
  }
  const checked = replay(policy, bundle, checker);
  if (values.receipt) {
    const [first, second] = values.receipt.map(readJson);
    verifyReceipt(policy, checked, first);
    verifyReceipt(policy, checked, second);
    if (first.verifier === second.verifier) throw new Error('Receipts must come from two distinct verifiers');
  }
  return checked;
}

try {
  console.log(JSON.stringify(main(), null, 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
