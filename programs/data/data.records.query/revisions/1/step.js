// Custodium pure-step/1 program: data.records.query r1 (DATA-01 named SELECT & bounded JOIN)
// Dispatches a single allowlisted read-only db.records.select/1 or db.records.join/1 call
// to the caller-specified project_id. Rejects forbidden SQL/DSN/identity/control parameter
// keys and mutually exclusive offset+cursor before planning any call, requires host
// read_only_enforced=true, and preserves unmatched NULL cells and ordered multiplicity verbatim.

var FORBIDDEN_PARAM_KEYS = {
  sql: true,
  query: true,
  raw_sql: true,
  statement: true,
  stmt: true,
  where: true,
  order_by: true,
  group_by: true,
  having: true,
  select: true,
  from: true,
  join: true,
  table: true,
  tables: true,
  cte: true,
  pragma: true,
  attach: true,
  dsn: true,
  db: true,
  db_path: true,
  database: true,
  database_url: true,
  connection: true,
  connection_string: true,
  conn: true,
  uri: true,
  url: true,
  sqlite_path: true,
  sqlite_uri: true,
  file: true,
  filepath: true,
  path: true,
  host: true,
  port: true,
  tenant: true,
  tenant_id: true,
  org_id: true,
  namespace: true,
  principal: true,
  actor: true,
  actor_id: true,
  scope: true,
  scopes: true,
  query_name: true,
  limit: true,
  offset: true,
  cursor: true,
  columns: true
};

var PARAM_NAME_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;
var COLUMN_NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

function isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function isFlagSet(v) {
  return v !== undefined && v !== null && v !== false;
}

function isNonNegInt(v) {
  return typeof v === "number" && Math.floor(v) === v && v >= 0;
}

function isPosInt(v) {
  return typeof v === "number" && Math.floor(v) === v && v >= 1;
}

function isScalar(v) {
  if (v === null) return true;
  var t = typeof v;
  if (t === "string" || t === "boolean") return true;
  if (t === "number") return isFinite(v);
  return false;
}

function errResult(input, status, reason) {
  return {
    result: {
      status: status,
      project_id: input.project_id,
      mode: input.mode,
      query_name: input.query_name,
      rows: [],
      columns: [],
      pagination: null,
      snapshot: null,
      contract: null,
      release_receipt: null,
      reason: reason
    }
  };
}

function step(input, state) {
  if (!state || state.round === 0) {
    if (input.mode !== "select" && input.mode !== "join") {
      return errResult(input, "invalid_arguments", "mode must be 'select' or 'join'");
    }
    var hasOffset = input.offset !== undefined && input.offset !== null;
    var hasCursor = input.cursor !== undefined && input.cursor !== null;
    if (hasOffset && hasCursor) {
      return errResult(input, "invalid_arguments", "specify either offset or cursor, not both");
    }

    var callArgs = {};
    if (input.params !== undefined && input.params !== null) {
      if (!isPlainObj(input.params)) {
        return errResult(input, "invalid_arguments", "params must be an object");
      }
      var keys = Object.keys(input.params);
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        var folded = k.toLowerCase();
        if (k.indexOf("__") === 0 || FORBIDDEN_PARAM_KEYS[folded]) {
          return errResult(input, "invalid_arguments", "forbidden parameter key: " + k);
        }
        if (!PARAM_NAME_PATTERN.test(k)) {
          return errResult(input, "invalid_arguments", "invalid parameter key: " + k);
        }
        var val = input.params[k];
        if (!isScalar(val)) {
          return errResult(input, "invalid_arguments", "parameter value must be a finite scalar or null: " + k);
        }
        callArgs[k] = val;
      }
    }

    callArgs.query_name = input.query_name;
    if (input.columns !== undefined && input.columns !== null) {
      if (!Array.isArray(input.columns) || input.columns.length === 0) {
        return errResult(input, "invalid_arguments", "columns must be a non-empty array");
      }
      var colList = [];
      for (var ci = 0; ci < input.columns.length; ci++) {
        var cname = input.columns[ci];
        if (typeof cname !== "string" || !COLUMN_NAME_PATTERN.test(cname)) {
          return errResult(input, "invalid_arguments", "invalid column identifier");
        }
        colList.push(cname);
      }
      callArgs.columns = colList;
    }
    if (input.limit !== undefined && input.limit !== null) {
      if (!isPosInt(input.limit) || input.limit > 100) {
        return errResult(input, "invalid_arguments", "limit must be an integer between 1 and 100");
      }
      callArgs.limit = input.limit;
    }
    if (hasOffset) {
      if (!isNonNegInt(input.offset)) {
        return errResult(input, "invalid_arguments", "offset must be a non-negative integer");
      }
      callArgs.offset = input.offset;
    }
    if (hasCursor) {
      if (typeof input.cursor !== "string" || input.cursor.length === 0 || input.cursor.length > 512) {
        return errResult(input, "invalid_arguments", "cursor must be a non-empty string");
      }
      callArgs.cursor = input.cursor;
    }

    var iface = input.mode === "select" ? "db.records.select/1" : "db.records.join/1";
    return {
      calls: [
        {
          interface: iface,
          project_id: input.project_id,
          args: callArgs
        }
      ],
      memo: {
        mode: input.mode,
        query_name: input.query_name,
        limit: input.limit !== undefined ? input.limit : null
      }
    };
  }

  var res = state.results && Array.isArray(state.results) ? state.results[0] : null;
  if (!isPlainObj(res)) {
    return errResult(input, "failed", "malformed SQL adapter response");
  }
  if (isFlagSet(res.denied) || isFlagSet(res.revoked)) {
    return errResult(input, "denied", String(res.reason || "database read denied"));
  }
  if (isFlagSet(res.unavailable)) {
    return errResult(input, "unavailable", String(res.reason || "database source unavailable"));
  }

  var rows = res.rows;
  var cols = res.columns;
  var pag = res.pagination;
  var snap = res.snapshot;
  var contract = res.contract;
  var receipt = res.release_receipt;

  if (!Array.isArray(rows) || !Array.isArray(cols) || !isPlainObj(pag) || !isPlainObj(snap) || !isPlainObj(contract) || !isPlainObj(receipt)) {
    return errResult(input, "failed", "incomplete SQL adapter response envelope");
  }
  if (snap.read_only !== true || receipt.read_only_enforced !== true) {
    return errResult(input, "failed", "host response did not prove read-only enforcement");
  }
  if (contract.query_name !== input.query_name || contract.query_kind !== input.mode) {
    return errResult(input, "failed", "host response contract does not match requested query_name or mode");
  }
  if (receipt.query_name !== input.query_name) {
    return errResult(input, "failed", "release receipt query_name mismatch");
  }
  if (!isNonNegInt(pag.returned_rows) || !isNonNegInt(receipt.row_count) || pag.returned_rows !== rows.length || receipt.row_count !== rows.length) {
    return errResult(input, "failed", "returned row count disagrees with pagination or release receipt");
  }
  if (input.limit !== undefined && input.limit !== null && rows.length > input.limit) {
    return errResult(input, "failed", "returned rows exceed requested page limit");
  }

  // Copy projected rows verbatim: preserve literal null values and duplicate-key row multiplicity in exact order.
  var cleanCols = [];
  for (var k = 0; k < cols.length; k++) {
    if (typeof cols[k] !== "string" || !COLUMN_NAME_PATTERN.test(cols[k])) {
      return errResult(input, "failed", "invalid column name in host response");
    }
    cleanCols.push(cols[k]);
  }
  var cleanRows = [];
  for (var r = 0; r < rows.length; r++) {
    var row = rows[r];
    if (!isPlainObj(row)) {
      return errResult(input, "failed", "non-object row in host response");
    }
    var outRow = {};
    for (var c = 0; c < cleanCols.length; c++) {
      var colName = cleanCols[c];
      if (!Object.prototype.hasOwnProperty.call(row, colName)) {
        return errResult(input, "failed", "row missing declared column: " + colName);
      }
      outRow[colName] = row[colName];
    }
    cleanRows.push(outRow);
  }

  var cleanSnap = {
    source_id: String(snap.source_id),
    schema_version: String(snap.schema_version),
    snapshot_id: String(snap.snapshot_id),
    snapshot_digest: String(snap.snapshot_digest),
    read_only: true
  };
  if (typeof snap.engine === "string") cleanSnap.engine = snap.engine;
  if (snap.sqlite_schema_version !== undefined) cleanSnap.sqlite_schema_version = snap.sqlite_schema_version;
  if (snap.sqlite_data_version !== undefined) cleanSnap.sqlite_data_version = snap.sqlite_data_version;
  if (typeof snap.pg_isolation === "string") cleanSnap.pg_isolation = snap.pg_isolation;
  if (typeof snap.pg_server_version_num === "string") cleanSnap.pg_server_version_num = snap.pg_server_version_num;

  return {
    result: {
      status: "ok",
      project_id: input.project_id,
      mode: input.mode,
      query_name: input.query_name,
      rows: cleanRows,
      columns: cleanCols,
      pagination: {
        limit: pag.limit,
        offset: pag.offset,
        returned_rows: pag.returned_rows,
        has_more: Boolean(pag.has_more),
        next_offset: pag.next_offset === undefined ? null : pag.next_offset,
        next_cursor: pag.next_cursor === undefined ? null : pag.next_cursor
      },
      snapshot: cleanSnap,
      contract: {
        contract_schema: contract.contract_schema,
        query_name: contract.query_name,
        query_kind: contract.query_kind,
        query_contract_digest: contract.query_contract_digest,
        source_id: contract.source_id,
        source_contract_digest: contract.source_contract_digest,
        allowed_columns: contract.allowed_columns,
        projected_columns: contract.projected_columns,
        join_semantics: contract.join_semantics === undefined ? null : contract.join_semantics,
        limits: contract.limits
      },
      release_receipt: {
        receipt_schema: receipt.receipt_schema,
        invocation_id: receipt.invocation_id,
        call_key: receipt.call_key,
        principal: receipt.principal,
        tenant_scope_digest: receipt.tenant_scope_digest,
        query_name: receipt.query_name,
        query_contract_digest: receipt.query_contract_digest,
        source_contract_digest: receipt.source_contract_digest,
        snapshot_digest: receipt.snapshot_digest,
        result_digest: receipt.result_digest,
        row_count: receipt.row_count,
        payload_bytes: receipt.payload_bytes,
        read_only_enforced: true
      }
    }
  };
}
