/**
 * Custodium pure-step/1 program: pages.artifact.publish
 * Creates a private-by-default page on Pages Arcana and optionally enables unlisted sharing.
 * Receives no credentials; only returns finite host-dispatched call plans.
 */
export function step(input, state) {
  const phase = state && state.phase ? state.phase : "init";

  if (phase === "init") {
    return {
      kind: "call",
      memo: { phase: "created" },
      calls: [
        {
          id: "create_page",
          ref: "pages.create/1",
          input: {
            title: input.title,
            archetype: input.archetype || "custom",
            html: input.html,
            css: input.css || "",
            ttlDays: input.ttlDays || 7
          }
        }
      ]
    };
  }

  if (phase === "created") {
    const created = state.results && state.results.create_page;
    if (!created || !created.id) {
      return { kind: "done", output: { status: "failed", reason: "page creation failed" } };
    }
    if (input.shareUnlisted === true) {
      return {
        kind: "call",
        memo: { phase: "shared", page: created },
        calls: [
          {
            id: "share_page",
            ref: "pages.share/1",
            input: { pageId: created.id, visibility: "unlisted" }
          }
        ]
      };
    }
    return {
      kind: "done",
      output: {
        status: "published",
        pageId: created.id,
        visibility: created.visibility,
        links: created.links
      }
    };
  }

  if (phase === "shared") {
    const shared = state.results && state.results.share_page;
    return {
      kind: "done",
      output: {
        status: "published",
        pageId: shared.id,
        visibility: shared.visibility,
        links: shared.links
      }
    };
  }

  return { kind: "done", output: { status: "failed", reason: "unknown phase" } };
}
