// Cloudflare Email Worker: receives invoice mail via Email Routing and posts it to cloudtab.
// Secrets: CLOUDTAB_URL (e.g. https://bills.example.com) and CLOUDTAB_TOKEN (= INGEST_TOKEN).
// Optional var FORWARD_TO keeps a copy in a verified mailbox.
export default {
  async email(message, env) {
    const raw = await new Response(message.raw).arrayBuffer();
    const res = await fetch(`${env.CLOUDTAB_URL.replace(/\/$/, "")}/api/ingest/email`, {
      method: "POST",
      headers: { Authorization: `Bearer ${env.CLOUDTAB_TOKEN}`, "Content-Type": "message/rfc822" },
      body: raw,
    });
    if (env.FORWARD_TO) await message.forward(env.FORWARD_TO);
    // bounce rather than drop: the forwarding mailbox then shows the failure
    if (!res.ok) message.setReject(`cloudtab returned ${res.status}`);
  },
};
