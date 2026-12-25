// Custodium pure-step/1 program: mail.tick.close r1
// The fixed writes of a mail tick, after the model judged: send the replies handed to it, comment the card, then
// mark the named letters handled (this marks them read). The model writes every text; this program writes none.
//
// One reply per letter: a letter the caller already answered gets no second reply, whatever the new text says.
// A repeated run must not send twice. The host's replay by idempotency_key covers the same key only, and its
// target key is derived from the invocation, so a run under a new key would send again. Therefore the program
// reads before it writes: a reply is skipped when the thread of the letter already holds a reply of the caller
// to that letter to its sender; the comment is skipped when the newest 100 comments hold the same text.
// Two runs at the same moment can both pass the read; nothing here prevents that.
// The host raises on the first refused call and dispatches nothing after it.

function isObj(v) { return v !== null && typeof v === "object" && !Array.isArray(v); }
function isInt(v) { return typeof v === "number" && Math.floor(v) === v; }
function norm(s) { return typeof s === "string" ? s.replace(/\r\n/g, "\n").trim() : ""; }

function failed(reason) {
  return { result: { status: "failed", reason: reason, sent: [], skipped: [], comment: "none",
                     marked_handled: [], marks_read: false } };
}

function step(input, state) {
  var replies = input.replies || [];
  var handled = input.mark_handled || [];
  var mail = input.mail_project_id;

  if (state.round === 0) {
    var calls = replies.map(function (r) {
      return { interface: "mail.mailbox.get_thread/1", project_id: mail, args: { message_id: r.in_reply_to } };
    });
    if (replies.length > 0) {   // last, so the thread answers keep the positions of the replies
      calls.push({ interface: "mail.mailbox.unread_count/1", project_id: mail, args: {} });
    }
    if (input.comment !== undefined) {
      calls.push({ interface: "muneral.task.comments.list/1", project_id: input.card_project_id,
                   args: { task_id: input.task_id, page: 1, limit: 100 } });
    }
    if (calls.length === 0) return plan(input, mail, [], [], "none", handled);
    return { calls: calls, memo: { phase: "checked" } };
  }

  if (state.round === 1 && state.memo.phase === "checked") {
    var toSend = [];
    var skipped = [];
    var seen = {};
    var self = null;
    if (replies.length > 0) {
      var me = state.results[replies.length];
      if (!isObj(me) || typeof me.agent !== "string" || !me.agent) return failed("unread_count: no agent name");
      self = me.agent;
    }
    for (var i = 0; i < replies.length; i++) {
      var r = replies[i];
      var th = state.results[i];
      if (!isObj(th) || !Array.isArray(th.messages)) return failed("get_thread: unexpected shape");
      var target = null;
      var earlier = null;
      var j;
      for (j = 0; j < th.messages.length; j++) {
        if (isObj(th.messages[j]) && th.messages[j].id === r.in_reply_to) target = th.messages[j];
      }
      // one bad reply refuses the whole run before anything is sent
      if (target === null || typeof target.from_agent !== "string" || !target.from_agent) {
        return failed("letter " + r.in_reply_to + " is not in the thread that was read; nothing was sent");
      }
      for (j = 0; j < th.messages.length; j++) {
        var x = th.messages[j];
        if (isObj(x) && x.from_agent === self && x.in_reply_to === r.in_reply_to && x.to_agent === target.from_agent) {
          // the same text wins over another one when the thread holds both
          if (earlier === null || norm(x.body) === norm(r.body)) earlier = x;
        }
      }
      if (earlier !== null) {
        skipped.push({ in_reply_to: r.in_reply_to, id: earlier.id,
                       reason: norm(earlier.body) === norm(r.body) ? "already_sent" : "already_answered" });
      } else if (seen[r.in_reply_to]) {
        skipped.push({ in_reply_to: r.in_reply_to, reason: "repeated_in_input", id: null });
      } else {
        seen[r.in_reply_to] = true;
        var args = { body: r.body, kind: "reply", in_reply_to: r.in_reply_to, to_agent: target.from_agent };
        if (typeof target.channel === "string" && target.channel) args.channel = target.channel;
        toSend.push(args);
      }
    }
    var comment = "none";
    if (input.comment !== undefined) {
      var c = state.results[replies.length > 0 ? replies.length + 1 : 0];
      if (!isObj(c) || !Array.isArray(c.data)) return failed("task.comments.list: unexpected shape");
      var there = c.data.some(function (row) { return isObj(row) && norm(row.body) === norm(input.comment); });
      comment = there ? "already_there" : "add";
    }
    return plan(input, mail, toSend, skipped, comment, handled);
  }

  // last round: the answers of the writes, in the order they were planned
  var memo = state.memo;
  var sent = [];
  for (var s = 0; s < memo.sends.length; s++) {
    var res = state.results[s];
    sent.push({ in_reply_to: memo.sends[s], id: isObj(res) && isInt(res.id) ? res.id : null });
  }
  return done(sent, memo.skipped, memo.comment === "add" ? "added" : memo.comment, memo.handled);
}

// One round of writes. The host runs them in this order and stops at the first refusal: replies, then the card
// comment, then the marks, so a letter is marked only after the answers and the record are out.
function plan(input, mail, toSend, skipped, comment, handled) {
  var calls = toSend.map(function (args) {
    return { interface: "mail.mailbox.send_message/1", project_id: mail, args: args };
  });
  if (comment === "add") {
    calls.push({ interface: "muneral.task.comment.add/1", project_id: input.card_project_id,
                 args: { task_id: input.task_id, body: input.comment } });
  }
  handled.forEach(function (id) {
    calls.push({ interface: "mail.mailbox.set_message_state/1", project_id: mail,
                 args: { message_id: id, read: true, handled: true } });
  });
  if (calls.length === 0) return done([], skipped, comment, []);
  return { calls: calls, memo: { phase: "written", sends: toSend.map(function (a) { return a.in_reply_to; }),
                                 skipped: skipped, comment: comment, handled: handled } };
}

function done(sent, skipped, comment, handled) {
  return { result: { status: "ok", sent: sent, skipped: skipped, comment: comment, marked_handled: handled,
                     marks_read: handled.length > 0 } };
}
