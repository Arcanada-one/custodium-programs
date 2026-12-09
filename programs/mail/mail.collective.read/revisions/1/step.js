// Custodium pure-step/1 program: mail.collective.read r1 (MAIL-01 Collective mailbox read)
// Supports bounded non-mutating list, unread_peek, get, and thread reads over agent-mailbox.
// Never accepts caller-supplied peek or impersonation identity fields; unread_peek relies on
// trusted host fixed_query {"peek": "true"} and never invents an unread continuation cursor.

function isFlagSet(val) {
  return val !== undefined && val !== null && val !== false;
}

function isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function isPosInt(v) {
  return typeof v === "number" && Math.floor(v) === v && v >= 1;
}

function isNonNegInt(v) {
  return typeof v === "number" && Math.floor(v) === v && v >= 0;
}

function errResult(input, status, reason) {
  return {
    result: {
      status: status,
      project_id: input.project_id,
      operation: input.operation,
      messages: [],
      count: 0,
      complete: false,
      continuationSupported: false,
      nextBeforeId: null,
      peekEnforced: input.operation === "unread_peek",
      reason: reason
    }
  };
}

function normalizeMessage(m) {
  if (!isPlainObj(m)) return null;
  if (!isPosInt(m.id)) return null;
  if (typeof m.channel !== "string" || !m.channel) return null;
  if (typeof m.from_agent !== "string" || !m.from_agent) return null;
  if (m.to_agent !== undefined && m.to_agent !== null && typeof m.to_agent !== "string") return null;
  if (typeof m.kind !== "string" || !m.kind) return null;
  if (m.thread_id !== undefined && m.thread_id !== null && !isPosInt(m.thread_id)) return null;
  if (m.in_reply_to !== undefined && m.in_reply_to !== null && !isPosInt(m.in_reply_to)) return null;
  if (typeof m.body !== "string") return null;
  if (typeof m.created_at !== "string" || !m.created_at) return null;

  var out = {
    id: m.id,
    channel: m.channel,
    from_agent: m.from_agent,
    to_agent: m.to_agent === undefined ? null : m.to_agent,
    kind: m.kind,
    thread_id: m.thread_id === undefined ? null : m.thread_id,
    in_reply_to: m.in_reply_to === undefined ? null : m.in_reply_to,
    body: m.body,
    created_at: m.created_at
  };

  if (m.kind === "task") {
    if (m.status !== undefined) out.status = m.status;
    if (m.assignee !== undefined) out.assignee = m.assignee;
    if (m.result !== undefined) out.result = m.result;
    if (m.updated_at !== undefined) out.updated_at = m.updated_at;
  }
  return out;
}

function normalizeAscending(arr, maxLen, beforeId) {
  if (!Array.isArray(arr) || arr.length > maxLen) return null;
  var out = [];
  var prevId = 0;
  for (var i = 0; i < arr.length; i++) {
    var msg = normalizeMessage(arr[i]);
    if (!msg) return null;
    if (msg.id <= prevId) return null;
    if (beforeId !== null && msg.id >= beforeId) return null;
    prevId = msg.id;
    out.push(msg);
  }
  return out;
}

function step(input, state) {
  var limit = input.limit || 20;

  if (!state || state.round === 0) {
    if (input.operation === "list") {
      var listArgs = {
        channel: input.channel || "general",
        limit: limit
      };
      if (input.before_id !== undefined) {
        listArgs.before_id = input.before_id;
      }
      return {
        calls: [
          {
            interface: "mail.collective.messages.list/1",
            project_id: input.project_id,
            args: listArgs
          }
        ],
        memo: { op: "list", limit: limit, channel: listArgs.channel, before_id: input.before_id || null }
      };
    }

    if (input.operation === "unread_peek") {
      // Never pass peek or agent as arguments: fixed_query {"peek": "true"} and personal auth.callers enforce both.
      var peekArgs = { limit: limit };
      if (input.channel !== undefined) {
        peekArgs.channel = input.channel;
      }
      return {
        calls: [
          {
            interface: "mail.collective.messages.unread_peek/1",
            project_id: input.project_id,
            args: peekArgs
          }
        ],
        memo: { op: "unread_peek", limit: limit, channel: input.channel || null }
      };
    }

    if (input.operation === "get") {
      return {
        calls: [
          {
            interface: "mail.collective.messages.get/1",
            project_id: input.project_id,
            args: { message_id: input.message_id }
          }
        ],
        memo: { op: "get", message_id: input.message_id }
      };
    }

    if (input.operation === "thread") {
      return {
        calls: [
          {
            interface: "mail.collective.threads.get/1",
            project_id: input.project_id,
            args: { thread_id: input.thread_id }
          }
        ],
        memo: { op: "thread", thread_id: input.thread_id }
      };
    }

    return errResult(input, "failed", "unsupported operation");
  }

  var res = state.results && Array.isArray(state.results) ? state.results[0] : null;
  if (isPlainObj(res)) {
    if (isFlagSet(res.denied) || isFlagSet(res.revoked)) {
      return errResult(input, "denied", String(res.reason || "mailbox read denied"));
    }
    if (isFlagSet(res.not_found)) {
      return errResult(input, "not_found", String(res.reason || "mailbox resource not visible or not found"));
    }
    if (isFlagSet(res.unavailable)) {
      return errResult(input, "unavailable", String(res.reason || "mailbox producer unavailable"));
    }
  }

  if (input.operation === "list") {
    var rawList = Array.isArray(res) ? res : (isPlainObj(res) && Array.isArray(res.messages) ? res.messages : null);
    var beforeId = input.before_id !== undefined ? input.before_id : null;
    var listMsgs = normalizeAscending(rawList, limit, beforeId);
    if (listMsgs === null) {
      return errResult(input, "failed", "malformed or out-of-order message list response");
    }
    var fullPage = listMsgs.length === limit;
    return {
      result: {
        status: "ok",
        project_id: input.project_id,
        operation: "list",
        channel: input.channel || "general",
        messages: listMsgs,
        count: listMsgs.length,
        complete: !fullPage,
        continuationSupported: true,
        nextBeforeId: fullPage ? listMsgs[0].id : null,
        peekEnforced: false
      }
    };
  }

  if (input.operation === "unread_peek") {
    if (!isPlainObj(res) || typeof res.agent !== "string" || !res.agent) {
      return errResult(input, "failed", "malformed unread_peek response: agent required");
    }
    if (!isNonNegInt(res.count) || !isNonNegInt(res.remaining)) {
      return errResult(input, "failed", "malformed unread_peek response: count and remaining must be non-negative integers");
    }
    var unreadMsgs = normalizeAscending(res.messages, limit, null);
    if (unreadMsgs === null || res.count !== unreadMsgs.length || res.count > res.remaining) {
      return errResult(input, "failed", "unread_peek count/remaining mismatch or invalid messages");
    }
    var unreadOut = {
      status: "ok",
      project_id: input.project_id,
      operation: "unread_peek",
      agent: res.agent,
      messages: unreadMsgs,
      count: res.count,
      remaining: res.remaining,
      complete: res.count === res.remaining,
      continuationSupported: false,
      nextBeforeId: null,
      peekEnforced: true
    };
    if (input.channel !== undefined) {
      unreadOut.channel = input.channel;
    }
    return { result: unreadOut };
  }

  if (input.operation === "get") {
    var one = normalizeMessage(res);
    if (!one || one.id !== input.message_id) {
      return errResult(input, "failed", "malformed message response or id mismatch");
    }
    return {
      result: {
        status: "ok",
        project_id: input.project_id,
        operation: "get",
        channel: one.channel,
        messages: [one],
        count: 1,
        complete: true,
        continuationSupported: false,
        nextBeforeId: null,
        peekEnforced: false
      }
    };
  }

  if (input.operation === "thread") {
    if (!isPlainObj(res) || res.thread_id !== input.thread_id) {
      return errResult(input, "failed", "malformed thread response or thread_id mismatch");
    }
    var threadMsgs = normalizeAscending(res.messages, 100, null);
    if (threadMsgs === null) {
      return errResult(input, "failed", "malformed or out-of-order thread messages");
    }
    return {
      result: {
        status: "ok",
        project_id: input.project_id,
        operation: "thread",
        thread_id: res.thread_id,
        messages: threadMsgs,
        count: threadMsgs.length,
        complete: true,
        continuationSupported: false,
        nextBeforeId: null,
        peekEnforced: false
      }
    };
  }

  return errResult(input, "failed", "unsupported operation");
}
