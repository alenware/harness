/* Devnet marketplace actions. Transaction approvals stay in the selected wallet. */
window.lawbountyDevnetReady = (async () => {
  "use strict";
  const api = await window.lawbountyEscrowReady;
  const maxProofBytes = 128 * 1024;
  let pending = false;
  const shorten = (value, start, end) => value.slice(0,start) + "…" + value.slice(-end);
  const explorer = (type, value) => "https://explorer.solana.com/" + type + "/" + encodeURIComponent(value) + "?cluster=devnet";
  const download = (name, value) => {
    const link = document.createElement("a");
    const file = value instanceof Uint8Array ? new Blob([value],{type:"application/octet-stream"})
      : new Blob([JSON.stringify(value, null, 2) + "\n"], {type:"application/json"});
    link.href = URL.createObjectURL(file);
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const rawFile = async (file, max) => {
    if (!file || !file.size || file.size > max) throw new Error("Select a nonempty file within the displayed size limit.");
    return new Uint8Array(await file.arrayBuffer());
  };
  const amount = (value) => {
    if (!/^\d{1,9}(\.\d{1,9})?$/.test(value)) throw new Error("Enter a positive SOL amount with up to nine decimals.");
    const [whole, fraction = ""] = value.split(".");
    const n = BigInt(whole) * 1_000_000_000n + BigInt(fraction.padEnd(9, "0"));
    if (n === 0n) throw new Error("The bounty reward must be positive.");
    return n;
  };
  const showAmount = (n) => {
    const fraction = String(n % 1_000_000_000n).padStart(9, "0").replace(/0+$/, "");
    return String(n / 1_000_000_000n) + (fraction ? "." + fraction : "");
  };
  const get = async (address, type) => {
    const data = await api.rpc.getAccountInfo(api.key(address));
    if (!data) throw new Error(type + " is not confirmed on devnet.");
    return api.readAccount(type, data);
  };
  const bountyStateClass = (state) => "pill p-" + ({Open:"blue", Verified:"teal", Paid:"green", Refunded:"grey"})[state];

  async function readBuyerStats(address, funder) {
    // Bounty starts with an eight-byte discriminator and a 32-byte bounty ID.
    const accounts = await api.rpc.getProgramAccounts(api.id, {
      commitment:"finalized",
      filters:[{dataSize:250},{memcmp:{offset:40,bytes:funder}}],
    });
    if (!accounts.some(({pubkey}) => pubkey.toBase58() === address)) return null;
    const bounties = accounts.map(({account}) => api.readAccount("Bounty",account));
    if (bounties.some((bounty) => bounty.funder !== funder)) return null;
    const paid = bounties.filter((bounty) => bounty.state === "Paid").length;
    return {funded:bounties.length, paid, paidPct:Math.round(100 * paid / bounties.length)};
  }

  async function readMarketBounty(address) {
    const bounty = await get(address, "Bounty");
    const rewardText = showAmount(bounty.amount);
    const quorum = `${bounty.threshold} of ${bounty.verifiers.length}`;
    const verification = ["Verified", "Paid"].includes(bounty.state) ? quorum + " receipts" : quorum + " required";
    const buyerStats = await readBuyerStats(address,bounty.funder).catch(() => null);
    return {state:bounty.state, stateClass:bountyStateClass(bounty.state), funder:bounty.funder, rewardText, reward:Number(rewardText), verification, buyerStats};
  }

  function decodeBendFile(value) {
    if (typeof value !== "string" || value.length > Math.ceil(maxProofBytes / 3) * 4) throw new Error("Each Bend file must be at most 128 KiB.");
    const bytes = Uint8Array.from(atob(value), (character) => character.charCodeAt(0));
    if (!bytes.length || bytes.length > maxProofBytes) throw new Error("Each Bend file must contain between 1 byte and 128 KiB.");
    return bytes;
  }

  async function loadPublishedProof() {
    const response = await fetch("./demo-proof.json");
    if (!response.ok) throw new Error("The published Bend files are unavailable.");
    const bundle = await response.json();
    return {candidate:decodeBendFile(bundle.candidate), proof:decodeBendFile(bundle.proof)};
  }

  function renderPaidReport(main, featured, showFiles) {
    const steps = ["Bounty opened", "Proof submitted", "Receipts verified", "Paid"];
    main.innerHTML = `
      <section class="page wrap devnet-page" aria-labelledby="bend-report-title">
        <nav class="crumbs" aria-label="Breadcrumb"><a href="#/bounties">Bounties</a> / <span>${shorten(featured.address,6,4)}</span></nav>
        <section class="card">
          <div class="report-head" data-live-summary><div>
            <div class="rh-top"><span class="sub" role="status" data-live-state>Reading Devnet…</span></div>
            <h1 id="bend-report-title" tabindex="-1">${featured.title}</h1>
            <div class="b-meta"><span class="rh-id">${shorten(featured.address,6,4)}</span><span class="fn">speed-limiter</span><span class="tag">Solana Devnet</span></div>
            <div class="meta"><span>Buyer <a class="addr" data-bend-funder></a></span><span>Verification <b data-bend-quorum></b></span></div>
          </div><div class="reward-box"><div class="lbl">Reward</div><span class="sol xl"><svg class="sol-g" aria-hidden="true" focusable="false"><use href="#solg"></use></svg><span data-live-reward>—</span><span class="sol-u">SOL</span></span></div></div>
          <ol class="stepper bend-stepper" aria-label="Escrow progress" data-bend-steps hidden>${steps.map((label,index) =>
            `<li ${index === 3 ? 'class="cur" aria-current="step"' : 'class="done"'}><span class="n" aria-hidden="true">${index === 3 ? "4" : "✓"}</span>${label}</li>`).join("")}</ol>
        </section>
        <div class="detail" data-bend-details hidden>
          <div class="maincol">
            <section class="card" aria-labelledby="bend-candidate-title">
              <div class="card-h"><h2 id="bend-candidate-title">Candidate</h2><span class="pill p-green">Verified</span></div>
              <dl class="kv">
                <dt>Submission</dt><dd><a data-bend-submission target="_blank" rel="noopener noreferrer"></a></dd>
                <dt>Author</dt><dd><a data-bend-author target="_blank" rel="noopener noreferrer"></a></dd>
                <dt>Candidate digest</dt><dd data-bend-candidate></dd>
                <dt>Proof digest</dt><dd data-bend-proof></dd>
              </dl>
              <p class="offchain">The escrow accepted two signed receipts for this Bend proof.</p>
            </section>
            <section class="card" data-bend-files tabindex="-1" aria-labelledby="bend-files-title">
              <div class="card-h"><h2 id="bend-files-title">Submission files</h2></div>
              <div class="card-b devnet-body"><p class="sub">Downloads are checked against the hashes recorded on Devnet.</p>
                <div class="devnet-actions">
                  <button type="button" class="btn btn-line" data-bend-file-candidate>Download CANDIDATE.bend</button>
                  <button type="button" class="btn btn-line" data-bend-file-proof>Download PROOF.bend</button>
                </div><p class="sub" role="status" data-bend-file-status></p>
              </div>
            </section>
            <section class="card" aria-labelledby="bend-digests-title">
              <div class="card-h"><h2 id="bend-digests-title">Digests locked at open</h2><span class="sub">SHA-256</span></div>
              <dl class="kv"><dt>Policy</dt><dd data-bend-policy></dd><dt>Laws</dt><dd data-bend-laws></dd><dt>Checker</dt><dd data-bend-checker></dd></dl>
            </section>
            <section class="card" aria-labelledby="bend-activity-title">
              <div class="card-h"><h2 id="bend-activity-title">Activity</h2><span class="sub">${featured.activity.length} transactions</span></div>
              <ol class="tl">${featured.activity.map(([label,slot,signature]) =>
                `<li><span class="av prog" aria-hidden="true">✓</span><div class="ev-h"><b>${label}</b></div>
                <div class="ev-f"><span>Slot ${slot}</span><a href="${explorer("tx", signature)}" target="_blank" rel="noopener noreferrer">View transaction</a></div></li>`).join("")}</ol>
            </section>
          </div>
          <aside class="side" aria-label="Escrow and verification">
            <section class="card panel" aria-labelledby="bend-escrow-title">
              <div class="card-h"><h2 id="bend-escrow-title">Escrow</h2><span class="pill p-green">Paid</span></div>
              <div class="esc-row"><div class="top"><span>Reward paid</span><span class="sol lg" data-bend-total></span></div>
                <p><a data-bend-payout target="_blank" rel="noopener noreferrer">View payout transaction</a></p></div>
              <div class="card-b devnet-body"><a class="btn btn-line btn-block" data-live-bounty href="${explorer("address",featured.address)}" target="_blank" rel="noopener noreferrer">Bounty in Explorer</a>
                <button type="button" class="btn btn-line btn-block" data-bend-download>Download public policy</button><p class="sub" role="status" data-bend-download-status></p></div>
            </section>
            <section class="card panel" aria-labelledby="bend-verified-title">
              <div class="card-h"><h2 id="bend-verified-title">Verifiers</h2></div>
              <dl class="kv"><dt>First verifier</dt><dd><a data-bend-verifier-first></a></dd><dt>Second verifier</dt><dd><a data-bend-verifier-second></a></dd></dl>
            </section>
          </aside>
        </div>
      </section>`;
    const page = main.firstElementChild;
    const field = (name) => page.querySelector(`[data-bend-${name}]`);
    const value = (name, text) => { field(name).textContent = text; };
    const linkedAddress = (name, address) => {
      const link = field(name);
      link.href = explorer("address",address);
      link.textContent = shorten(address,8,6);
      link.title = address;
    };
    const state = page.querySelector("[data-live-state]");
    Promise.all([get(featured.address,"Bounty"),get(featured.submission,"Submission")]).then(([bounty, submission]) => {
      if (bounty.state !== "Paid" || submission.bounty !== featured.address || !submission.verified) {
        throw new Error("The payout could not be verified on devnet.");
      }
      linkedAddress("funder",bounty.funder);
      linkedAddress("submission",featured.submission);
      linkedAddress("author",submission.author);
      linkedAddress("verifier-first",bounty.verifiers[0]);
      linkedAddress("verifier-second",bounty.verifiers[1]);
      for (const [name,digest] of Object.entries({policy:bounty.policy_digest,laws:bounty.law_digest,checker:bounty.checker_digest,
        candidate:submission.candidate_digest,proof:submission.proof_digest})) {
        value(name,shorten(digest,12,6));
        field(name).title = digest;
      }
      value("quorum",`${bounty.threshold} of ${bounty.verifiers.length} receipts`);
      value("total",showAmount(bounty.amount) + " SOL");
      field("payout").href = explorer("tx",featured.activity.at(-1)[2]);
      field("download").addEventListener("click", async () => {
        const policy = api.structurePolicy(bounty);
        if (await api.policyDigest(policy) === bounty.policy_digest) download("bounty-policy.json",policy);
        else value("download-status","The policy digest does not match Devnet.");
      });
      let publishedFiles;
      for (const name of ["candidate","proof"]) {
        field("file-" + name).addEventListener("click", async () => {
          try {
            value("file-status","Checking the file against Devnet…");
            publishedFiles ??= loadPublishedProof();
            const bytes = (await publishedFiles)[name];
            if (await api.hash(bytes) !== submission[name + "_digest"]) throw new Error("The published file does not match the submission hash.");
            download(name.toUpperCase() + ".bend",bytes);
            value("file-status","File verified against Devnet.");
          } catch (error) {
            publishedFiles = undefined;
            value("file-status",error.message);
          }
        });
      }
      page.querySelector("[data-live-reward]").textContent = showAmount(bounty.amount);
      field("steps").hidden = false;
      field("details").hidden = false;
      state.className = bountyStateClass(bounty.state);
      state.textContent = bounty.state;
      if (showFiles && page.isConnected) field("files").focus();
    }).catch(() => { state.textContent = "Paid bounty details unavailable on Devnet"; });
  }
  function bountyAddress(value) {
    const input = value.trim();
    if (!input.startsWith("http")) return api.key(input).toBase58();
    const url = new URL(input);
    const match = /^#\/devnet\/([1-9A-HJ-NP-Za-km-z]+)(?:\?|$)/.exec(url.hash);
    if (url.origin !== location.origin || !match) throw new Error("Paste a LawBounty Devnet bounty link or its address.");
    return api.key(match[1]).toBase58();
  }
  async function readHandoff(file) {
    const data = JSON.parse(new TextDecoder().decode(await rawFile(file, 360 * 1024)));
    if (data?.format !== "lawbounty-bend-submission/v1" || data.network !== "devnet" || data.program !== api.id.toBase58()) {
      throw new Error("Choose a LawBounty Bend submission package for this devnet program.");
    }
    return {bounty:bountyAddress(data.bounty), candidate:decodeBendFile(data.candidate), proof:decodeBendFile(data.proof)};
  }
  const formMarkup = `
    <section class="page wrap devnet-page" aria-labelledby="devnet-title">
      <header class="page-head"><div>
        <h1 id="devnet-title" tabindex="-1">Devnet</h1>
        <p>Fund a bounty and pay the author after two verifiers accept the Bend proof.</p>
      </div><div class="devnet-actions">
        <a class="btn btn-line" data-live-program target="_blank" rel="noopener noreferrer">Program in Explorer</a>
      </div></header>
      <div class="devnet-feedback">
        <p role="status" aria-live="polite" data-live-status></p>
        <a data-live-tx hidden target="_blank" rel="noopener noreferrer">View transaction on devnet</a>
      </div>
      <dl class="card stats devnet-summary" hidden data-live-summary>
        <div class="stat"><dt>Status</dt><dd><span class="pill" data-live-state></span></dd></div>
        <div class="stat"><dt>Reward</dt><dd class="sol"><span data-live-reward></span><span class="sol-u">SOL</span></dd></div>
        <div class="stat"><dt>Funder</dt><dd><a class="addr" data-live-funder target="_blank" rel="noopener noreferrer"></a></dd></div>
        <div class="stat"><dt>Deadline slot</dt><dd data-live-deadline></dd></div>
      </dl>
      <div class="hx-layout" data-live-workspace>
        <div>
          <form class="card" data-live-form="open">
            <div class="card-h"><h2>Open a bounty</h2></div>
            <div class="card-b devnet-body">
              <div class="devnet-fields">
                <label class="field">Reward in devnet SOL <input name="reward" inputmode="decimal" value="0.02" required></label>
                <label class="field">Load a public verifier list <input name="verifierList" type="file" accept=".json"></label>
                <label class="field">First verifier public key <input class="mono" name="verifierA" required></label>
                <label class="field">Second verifier public key <input class="mono" name="verifierB" required></label>
              </div>
              <details><summary>Advanced bounty settings</summary><div class="devnet-fields">
                <label class="field">Deadline in slots from now <input name="slots" type="number" min="500" max="2000000" value="100000"></label>
                <label class="field">Laws digest <input class="mono" name="laws" value="b5572f8a49ee78008b4eab9535615719b0f70a1d363988584a384404a1f9cf1b"></label>
                <label class="field">Checker digest <input class="mono" name="checker" value="2d82586b85ba5dd2a5fec3835a35b99b17057a84e022857e288a08d49517c711"></label>
              </div></details>
              <div class="devnet-actions"><button class="btn btn-pink">Sign and fund bounty</button></div>
            </div>
          </form>
          <form class="card" data-live-form="submit">
            <div class="card-h"><h2>Submit the proof</h2></div>
            <div class="card-b devnet-body">
              <div class="devnet-fields">
                <label class="field">Candidate file <input name="candidate" type="file" accept=".bend"></label>
                <label class="field">Proof file <input name="proof" type="file" accept=".bend"></label>
              </div>
              <label class="field">Or use a submission package from your agent <input name="handoff" type="file" accept=".json"></label>
              <p class="sub">Use two Bend files of up to 128 KiB each or one submission package. Your wallet will ask you to approve the proof manifest and the devnet transaction.</p>
              <details><summary>Prepare a package as an agent</summary>
                <p class="sub">Run <code>node prepare-submission.mjs &lt;bounty-link&gt; CANDIDATE.bend PROOF.bend submission-package.json</code>. <a href="./prepare-submission.mjs" download>Download the package generator</a></p>
              </details>
              <div class="devnet-actions"><button class="btn btn-pink">Sign and submit proof</button></div>
            </div>
          </form>
          <form class="card" data-live-form="record">
            <div class="card-h"><h2>Record two verifier receipts</h2></div>
            <div class="card-b devnet-body">
              <div class="devnet-fields">
                <label class="field">Two public receipt JSON files <input name="receipts" type="file" accept=".json" multiple required></label>
              </div>
              <details><summary>Use a specific submission address</summary>
                <label class="field">Submission address <input class="mono" name="submission"></label>
              </details>
              <div class="devnet-actions"><button class="btn btn-pink">Sign and register receipts</button></div>
            </div>
          </form>
          <section class="card" data-live-settle>
            <div class="card-h"><h2>Settle the bounty</h2></div>
            <div class="card-b devnet-actions">
              <button type="button" class="btn btn-pink" data-live="pay">Sign payout to author</button>
              <button type="button" class="btn btn-line" data-live="refund">Sign expired bounty refund</button>
            </div>
          </section>
        </div>
        <aside>
          <form class="card" data-live-form="load">
            <div class="card-h"><h2>Bounty account</h2></div>
            <div class="card-b devnet-body">
              <label class="field">Bounty link or address <input class="mono" name="bounty" required></label>
              <button class="btn btn-line btn-block">Read devnet account</button>
              <div class="devnet-body" data-live-account-links hidden>
                <a class="btn btn-line btn-block" data-live-bounty target="_blank" rel="noopener noreferrer">Bounty in Explorer</a>
                <button type="button" class="btn btn-line btn-block" data-live="policy">Download public policy</button>
              </div>
            </div>
          </form>
        </aside>
      </div>
    </section>`;

  function render(main, walletSession, connect, initialAddress, query, report) {
    const params = new URLSearchParams(query);
    if (report) {
      renderPaidReport(main, report, params.get("files") === "1");
      return;
    }
    const demo = params.get("demo");
    const settlement = params.get("settle");
    main.innerHTML = formMarkup;
    const find = (selector) => main.querySelector(selector);
    const form = (name) => find(`[data-live-form="${name}"]`);
    const entry = find('[name="bounty"]');
    const submissionEntry = find('[name="submission"]');
    const statusLine = find("[data-live-status]");
    const txLink = find("[data-live-tx]");
    find("[data-live-program]").href = explorer("address", api.id.toBase58());
    function status(text, signature) {
      statusLine.textContent = text;
      if (signature) {
        txLink.href = explorer("tx", signature);
        txLink.hidden = false;
      }
    }
    const address = () => bountyAddress(entry.value);
    async function showBounty(account = address()) {
      const bounty = await get(account, "Bounty");
      const state = find("[data-live-state]");
      state.className = bountyStateClass(bounty.state);
      state.textContent = bounty.state;
      find("[data-live-reward]").textContent = showAmount(bounty.amount);
      find("[data-live-deadline]").textContent = String(bounty.deadline_slot);
      const funder = find("[data-live-funder]");
      funder.textContent = shorten(bounty.funder,6,4);
      funder.title = bounty.funder;
      funder.href = explorer("address", bounty.funder);
      find("[data-live-bounty]").href = explorer("address", account);
      find("[data-live-account-links]").hidden = false;
      find("[data-live-summary]").hidden = false;
      if (!demo && !settlement) {
        const closed = bounty.state === "Paid" || bounty.state === "Refunded";
        form("open").hidden = true;
        form("submit").hidden = bounty.state !== "Open";
        form("record").hidden = bounty.state !== "Open";
        find("[data-live-settle]").hidden = closed;
        find("[data-live-workspace]").classList.toggle("hx-layout", !closed);
      }
      return bounty;
    }
    function user() {
      const session = walletSession();
      if (!session) { connect(); throw new Error("Connect a Solana wallet, then select the action again."); }
      return session;
    }
    async function run(action) {
      if (pending) return;
      pending = true;
      txLink.hidden = true;
      try { await action(); } catch (error) { status(error.message || "The operation failed."); }
      finally { pending = false; }
    }
    async function send(session, instructions) {
      const signature = await api.send(session, instructions, status);
      status("Confirmed on devnet.", signature);
    }
    function shareAddress(value) {
      history.replaceState(null, "", "#/devnet/" + value + (demo ? "?demo=" + encodeURIComponent(demo) : ""));
    }
    async function open(form) {
      const session = user();
      const funder = session.account.address;
      const values = new FormData(form);
      const verifiers = [values.get("verifierA"), values.get("verifierB")].map((x) => api.key(x.trim()).toBase58());
      if (verifiers[0] === verifiers[1]) throw new Error("Choose two distinct verifier keys.");
      const slots = Number(values.get("slots"));
      if (!Number.isInteger(slots) || slots < 500 || slots > 2000000) throw new Error("Enter a deadline of 500 to 2000000 slots.");
      const slot = await api.rpc.getSlot();
      const bounty = {bounty_id: api.hex(crypto.getRandomValues(new Uint8Array(32))), funder, verifiers,
        law_digest: values.get("laws").trim(), checker_digest: values.get("checker").trim(),
        deadline_slot: BigInt(slot + slots), amount: amount(values.get("reward").trim())};
      api.unhex(bounty.law_digest);
      api.unhex(bounty.checker_digest);
      const policy = api.structurePolicy(bounty);
      const account = api.pda("bounty", api.key(funder).toBytes(), api.unhex(bounty.bounty_id));
      await send(session, [api.ix("open", {funder, bounty: account}, {...bounty, threshold: 2,
        bounty_id: api.unhex(bounty.bounty_id), policy_digest: api.unhex(await api.policyDigest(policy)),
        law_digest: api.unhex(bounty.law_digest), checker_digest: api.unhex(bounty.checker_digest)})]);
      entry.value = account;
      shareAddress(account);
      await showBounty();
      download("bounty-policy.json", policy);
    }
    async function submit(form, demoProof) {
      const selected = new FormData(form);
      const upload = selected.get("handoff");
      const candidateFile = selected.get("candidate");
      const proofFile = selected.get("proof");
      if (upload?.size && (candidateFile?.size || proofFile?.size)) throw new Error("Choose the submission package or the two Bend files.");
      const handoff = upload?.size ? await readHandoff(upload) : null;
      const bountyAccount = entry.value.trim() ? address() : handoff?.bounty;
      if (!bountyAccount) throw new Error("Open a bounty link or paste its address before submitting a proof.");
      if (handoff && handoff.bounty !== bountyAccount) throw new Error("This submission package is for a different bounty.");
      const session = user();
      const bounty = await showBounty(bountyAccount);
      if (bounty.state !== "Open" || BigInt(await api.rpc.getSlot()) >= bounty.deadline_slot) {
        throw new Error("This bounty is no longer accepting submissions.");
      }
      const policy = api.structurePolicy(bounty);
      if (await api.policyDigest(policy) !== bounty.policy_digest) throw new Error("The public policy does not reproduce this account's digest.");
      entry.value = bountyAccount;
      shareAddress(bountyAccount);
      const author = session.account.address;
      const bundle = demoProof ?? handoff;
      const record = {author, candidate_digest: await api.hash(bundle?.candidate ?? await rawFile(candidateFile, maxProofBytes)),
        proof_digest: await api.hash(bundle?.proof ?? await rawFile(proofFile, maxProofBytes))};
      if (demoProof && (record.candidate_digest !== "cd28d4f3a29529cfca1e142b05f3931508fb0bffd334df802b34908b58c53e2b" ||
          record.proof_digest !== "181f12b1c9ba6d558f784f5416ad707964c7b3db9ccc287357eae8387948ed7c")) {
        throw new Error("The bundled Bend proof does not match the agreed example.");
      }
      const feature = session.wallet.features["solana:signMessage"];
      if (!feature?.signMessage || !session.account.chains.includes("solana:devnet")) {
        throw new Error("Connect a devnet wallet that can sign messages for the public submission manifest.");
      }
      const message = api.submissionMessage(bounty.policy_digest, record);
      status("Approve the public proof manifest in your wallet.");
      const [signed] = await feature.signMessage({account:session.account, message});
      const key = await crypto.subtle.importKey("raw", api.key(author).toBytes(), "Ed25519", false, ["verify"]);
      if (!await crypto.subtle.verify("Ed25519", key, signed.signature, message)) throw new Error("Wallet signed a different proof manifest.");
      const candidate = api.unhex(record.candidate_digest);
      const proof = api.unhex(record.proof_digest);
      const submission = api.pda("submission", api.key(bountyAccount).toBytes(), api.key(author).toBytes(), candidate, proof);
      if (!await api.rpc.getAccountInfo(api.key(submission))) {
        await send(session, [api.ix("submit", {author, bounty:bountyAccount, submission},
          {candidate_digest:candidate, proof_digest:proof})]);
      } else { status("Submission already exists on devnet."); }
      await get(submission, "Submission");
      download("submission.json", {author:api.spki(author), candidateDigest:record.candidate_digest,
        proofDigest:record.proof_digest, signature:api.base64(signed.signature)});
    }
    async function selectedSubmission(bountyAccount, bounty, receiptDigest) {
      let submission = submissionEntry.value.trim();
      if (!submission) {
        const matches = [];
        const accounts = await api.rpc.getProgramAccounts(api.id, {filters:[{dataSize:137}, {memcmp:{offset:8,bytes:bountyAccount}}]});
        for (const {pubkey, account} of accounts) {
          const record = api.readAccount("Submission", account);
          if (record.bounty !== bountyAccount) continue;
          if (receiptDigest ? await api.hash(api.submissionMessage(bounty.policy_digest, record)) === receiptDigest : record.verified) {
            matches.push(pubkey.toBase58());
          }
        }
        if (matches.length !== 1) throw new Error("A single matching submission could not be found. Use a specific submission address.");
        submission = matches[0];
      }
      submission = api.key(submission).toBase58();
      const entry = await get(submission, "Submission");
      if (entry.bounty !== bountyAccount) throw new Error("The submission belongs to a different bounty.");
      return {submission, entry};
    }
    async function record(form) {
      const session = user();
      const bountyAccount = address();
      const bounty = await showBounty(bountyAccount);
      const files = [...form.elements.receipts.files];
      if (files.length !== 2) throw new Error("Select two receipt files.");
      const receipts = await Promise.all(files.map(async (file) => JSON.parse(new TextDecoder().decode(await rawFile(file, 16384)))));
      const digest = receipts[0]?.submissionDigest;
      if (typeof digest !== "string" || !/^[a-f0-9]{64}$/.test(digest) || receipts[1]?.submissionDigest !== digest) {
        throw new Error("Both receipts must refer to the same submission.");
      }
      const {submission, entry} = await selectedSubmission(bountyAccount, bounty, digest);
      const native = await api.receiptInstruction(bounty, entry, receipts);
      await send(session, [native, api.ix("record_verification", {bounty:bountyAccount, submission})]);
      await showBounty(bountyAccount);
    }
    async function settle(refund) {
      const session = user();
      const bountyAccount = address();
      const bounty = await showBounty(bountyAccount);
      if (refund) {
        if (bounty.funder !== session.account.address || bounty.state !== "Open" || BigInt(await api.rpc.getSlot()) < bounty.deadline_slot) {
          throw new Error("Only the funder can refund an expired unverified bounty.");
        }
        await send(session, [api.ix("refund", {bounty:bountyAccount, funder:bounty.funder})]);
      } else {
        if (bounty.state !== "Verified") throw new Error("Register the two valid receipts before payout.");
        const {submission, entry} = await selectedSubmission(bountyAccount, bounty);
        if (!entry.verified) throw new Error("Choose the verified submission before payout.");
        await send(session, [api.ix("finalize_and_pay", {bounty:bountyAccount, submission, author:entry.author})]);
      }
      await showBounty(bountyAccount);
    }
    const actions = {open, submit, record, load:async () => {
      const account = address();
      await showBounty(account);
      entry.value = account;
      submissionEntry.value = "";
      shareAddress(account);
      status("Bounty loaded from devnet.");
    }};
    find('[name="handoff"]').addEventListener("change", (event) => run(async () => {
      const file = event.target.files[0];
      if (!file) return;
      const {bounty:account} = await readHandoff(file);
      if (entry.value.trim() && address() !== account) throw new Error("This submission package is for a different bounty.");
      const bounty = await showBounty(account);
      entry.value = account;
      shareAddress(account);
      status(bounty.state === "Open" ? "Submission package loaded. Review the bounty before you sign." : "This bounty is no longer accepting submissions.");
    }));
    find('[name="verifierList"]').addEventListener("change", (event) => run(async () => {
      const data = JSON.parse(new TextDecoder().decode(await rawFile(event.target.files[0], 4096)));
      if (!Array.isArray(data.verifiers) || data.verifiers.length !== 2) throw new Error("Choose a file with two public verifier keys.");
      const keys = data.verifiers.map((value) => api.key(value).toBase58());
      if (keys[0] === keys[1]) throw new Error("The two verifier keys must be distinct.");
      find('[name="verifierA"]').value = keys[0];
      find('[name="verifierB"]').value = keys[1];
      status("Two verifier public keys loaded.");
    }));
    main.querySelectorAll("[data-live-form]").forEach((form) => form.addEventListener("submit", (event) => {
      event.preventDefault(); run(() => actions[form.dataset.liveForm](form));
    }));
    find('[data-live="policy"]').addEventListener("click", () => run(async () => {
      const bounty = await showBounty();
      const policy = api.structurePolicy(bounty);
      if (await api.policyDigest(policy) !== bounty.policy_digest) throw new Error("The public policy does not reproduce this account's digest.");
      download("bounty-policy.json", policy);
    }));
    find('[data-live="pay"]').addEventListener("click", () => run(() => settle(false)));
    find('[data-live="refund"]').addEventListener("click", () => run(() => settle(true)));
    if (initialAddress) entry.value = initialAddress;
    if (demo || settlement) {
      find("[data-live-settle]").hidden = true;
      for (const name of ["open", "submit", "record"]) form(name).hidden = true;
      const card = document.createElement("section");
      card.className = "card";
      card.innerHTML = '<div class="card-h"><h2>Bend 2-of-2 demo</h2></div><div class="card-b devnet-body"><p></p><div class="devnet-actions"><button type="button" class="btn btn-pink" data-live-guided-action></button></div></div>';
      form("open").before(card);
      const button = card.querySelector("button");
      const description = card.querySelector("p");
      if (settlement) {
        description.textContent = "Register both verified receipts and pay the author in one devnet transaction.";
        button.textContent = "Verify receipts and pay the author";
        button.addEventListener("click", () => run(async () => {
          if (settlement.length > 12000) throw new Error("The receipt link is too large.");
          const session = user();
          const data = JSON.parse(atob(settlement));
          submissionEntry.value = data.submission;
          const bountyAccount = address();
          const bounty = await showBounty(bountyAccount);
          const {submission, entry} = await selectedSubmission(bountyAccount, bounty);
          if (bounty.state === "Paid") { button.disabled = true; status("The author has already been paid."); return; }
          if (bounty.state !== "Open") throw new Error("This bounty cannot accept the guided payout.");
          const native = await api.receiptInstruction(bounty, entry, data.receipts);
          await send(session, [native, api.ix("record_verification", {bounty:bountyAccount, submission}),
            api.ix("finalize_and_pay", {bounty:bountyAccount, submission, author:entry.author})]);
          await showBounty(bountyAccount);
          button.disabled = true;
        }));
      } else {
        const verifiers = demo.split(",").map((value) => api.key(value).toBase58());
        if (verifiers.length !== 2 || verifiers[0] === verifiers[1]) throw new Error("Invalid demo verifiers.");
        find('[name="verifierA"]').value = verifiers[0];
        find('[name="verifierB"]').value = verifiers[1];
        function updateStep() {
          description.textContent = entry.value
            ? "Submit the bundled speed-limiter proof. Your wallet first signs its manifest, then the devnet transaction."
            : "Fund the speed-limiter bounty with 0.02 devnet SOL. Two verifier public keys are already loaded.";
          button.textContent = entry.value ? "Submit the Bend proof" : "Fund bounty with 0.02 devnet SOL";
        }
        updateStep();
        button.addEventListener("click", () => run(async () => {
          if (!entry.value) { await open(form("open")); updateStep(); return; }
          user();
          await submit(form("submit"), await loadPublishedProof());
          button.disabled = true;
        }));
      }
    }
    if (initialAddress) run(showBounty);
  }
  return {render, readMarketBounty};
})();
