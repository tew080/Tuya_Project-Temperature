/**
 * Tuya T307 Monitor — pharmacy storage temperature logger
 * Sheets: Readings_YYYY-MM-DD (raw, current month) | YYYY-MM (raw archive of an old month)
 *         | Report (today's alerts) | Summary (day / week / month in one sheet)
 * Status vocabulary (same as the Python system):
 *   Readings : OK | TEMP LOW | TEMP HIGH | HUMIDITY HIGH | OFFLINE   (combined with ", ")
 *   Report   : TEMP LOW | TEMP HIGH | HUMIDITY HIGH | OFFLINE |
 *              TEMP RECOVERED | HUMIDITY RECOVERED | ONLINE
 * Report is derived from Readings only (Readings log every state change). "Events" batches are
 * acknowledged but ignored: they duplicate Readings and arrive out of order after an outage.
 * Limits/intervals shown in the explanation blocks are sent by the Python system in "setup".
 *
 * Retention
 *   Summary / day   : today only, cleared when a new day starts
 *   Summary / week  : weeks (Mon-Sun, clipped to the current month), cleared when a new month starts
 *   Summary / month : last KEEP_MONTHS months (including the current one)
 *   Raw data        : Readings_ day sheets stay for the current month; when a month ends they are merged
 *                     into one sheet named "YYYY-MM", which is deleted after KEEP_MONTHS months
 *
 * Summaries are refreshed by an hourly trigger (run installTriggers once) and, in addition, about
 * one minute after the first data of a new day arrives (so the new day shows up right after 00:00).
 */

const READINGS_PREFIX = "Readings";
const REPORT_SHEET = "Report";
const SUMMARY_SHEET = "Summary";
const LEGACY_SUMMARY_SHEETS = ["Daily_Summary", "Weekly_Summary", "Monthly_Summary"]; // replaced by Summary

// How many months to keep (current month included). Applies to the monthly summary rows and to the
// raw "YYYY-MM" archive sheets. 0 = never delete anything.
const KEEP_MONTHS = 12;

// Sheets number formats (lowercase mm is OK here)
const TS_FORMAT = "dd/mm/yyyy hh:mm:ss";
// Java SimpleDateFormat patterns for Utilities.formatDate (MM = month, mm = minutes!)
const J_DATE = "dd/MM/yyyy";
const J_DAY = "yyyy-MM-dd";
const J_MONTH = "yyyy-MM";

const MAX_ROWS = 1000;          // must be >= MAX_BATCH in data_logger.py
const DEDUP_TTL = 21600;
const LOCK_MS = 20000;
const YELLOW_A = "#FFF8E1";
const YELLOW_B = "#FFECB3";
const NEW_ROW_BG = "#FFF8E1";   // Report: rows added by the latest update
const NOTE_WIDTH = 560;

// Summary row colours
const DAY_BG = "#E6F4EA";
const MONTH_BG_A = "#E8F0FE";
const MONTH_BG_B = "#D2E3FC";

const PROP_LIMITS = "LIMITS";
const PROP_LAST_DAY = "LAST_SUMMARY_DAY";
const PROP_LAST_APPEND = "LAST_APPEND_AT";   // epoch ms of the last accepted Readings batch
const PROP_STALE_SENT = "STALE_ALERT_SENT";  // "1" while a "no data" e-mail is outstanding
// Dead-man's switch: e-mail when no Readings batch arrived for this long (the Python system
// writes at least one row per device every log_interval, so 20 min = it is really down).
const STALE_AFTER_MIN = 20;
// Used until the Python system sends its real values (seconds for *_interval / offline_after)
const DEFAULT_LIMITS = {
  temp_min: 2, temp_max: 8, hum_limit: 80,
  log_interval: 300, repeat_interval: 300, offline_after: 120
};

const KNOWN_READING = ["OK", "TEMP LOW", "TEMP HIGH", "HUMIDITY HIGH", "OFFLINE"];

// ── Column headers (same wording across sheets) ─────────────────────────────

const READINGS_HEADER = ["วัน-เวลา", "ชื่ออุปกรณ์", "รหัสอุปกรณ์", "อุณหภูมิ (°C)", "ความชื้น (%)", "สถานะ"];
const READINGS_FORMATS = [TS_FORMAT, "@", "@", "0.0", "0.0", "@"];

const REPORT_HEADER = ["วัน-เวลา", "ชื่ออุปกรณ์", "อุณหภูมิ (°C)", "ความชื้น (%)", "สถานะ"];
const REPORT_FORMATS = [TS_FORMAT, "@", "0.0", "0.0", "@"];

// One Summary sheet: day / week / month rows share the same columns.
const T_DAY = "รายวัน";
const T_WEEK = "รายสัปดาห์";
const T_MONTH = "รายเดือน";
const TYPE_ORDER = {};
TYPE_ORDER[T_DAY] = 0;
TYPE_ORDER[T_WEEK] = 1;
TYPE_ORDER[T_MONTH] = 2;

const SUMMARY_HEADER = ["ประเภท", "ช่วงเวลา", "ชื่ออุปกรณ์", "อุณหภูมิต่ำสุด (°C)", "อุณหภูมิสูงสุด (°C)",
                        "อุณหภูมิเฉลี่ย (°C)", "ความชื้นเฉลี่ย (%)", "TEMP HIGH (ครั้ง)", "TEMP LOW (ครั้ง)",
                        "HUMIDITY HIGH (ครั้ง)", "OFFLINE (ครั้ง)"];
const SUMMARY_FORMATS = ["@", "@", "@", "0.0", "0.0", "0.0", "0.0", "0", "0", "0", "0"];

// ── Limits sent by the Python system ────────────────────────────────────────

let _limits = null;

function getLimits_() {
  if (_limits) return _limits;
  const L = Object.assign({}, DEFAULT_LIMITS, { synced: false, at: 0 });
  try {
    const raw = PropertiesService.getScriptProperties().getProperty(PROP_LIMITS);
    if (raw) {
      const o = JSON.parse(raw);
      Object.keys(DEFAULT_LIMITS).forEach(function (k) {
        if (typeof o[k] === "number" && isFinite(o[k])) L[k] = o[k];
      });
      L.synced = true;
      L.at = Number(o.at) || 0;
    }
  } catch (err) { /* keep defaults */ }
  _limits = L;
  return L;
}

/** Lenient on purpose: a bad payload must never make "setup" fail (the client would stop logging). */
function saveLimits_(raw) {
  try {
    const o = {};
    Object.keys(DEFAULT_LIMITS).forEach(function (k) {
      const v = raw ? raw[k] : undefined;
      if (typeof v !== "number" || !isFinite(v)) throw new Error("bad " + k);
      o[k] = v;
    });
    if (o.temp_min >= o.temp_max) throw new Error("temp range");
    o.at = Date.now();
    PropertiesService.getScriptProperties().setProperty(PROP_LIMITS, JSON.stringify(o));
    _limits = null;
  } catch (err) {
    console.error("limits ignored: " + err);
  }
}

function f1_(v) { return Number(v).toFixed(1); }
function dur_(sec) { return sec < 60 ? Math.round(sec) + " วินาที" : Math.round(sec / 60) + " นาที"; }

function limitsLines_() {
  const L = getLimits_();
  const head = L.synced
    ? "เกณฑ์ที่ระบบหลักใช้ (รับจาก config.py เมื่อ " +
      Utilities.formatDate(new Date(L.at), SpreadsheetApp.getActiveSpreadsheet().getSpreadsheetTimeZone(), "dd/MM/yyyy HH:mm") + "):"
    : "เกณฑ์เริ่มต้น (ยังไม่ได้รับค่าจากระบบหลัก อัปเดตโค้ด Python แล้วรีสตาร์ตระบบ):";
  return [
    head,
    "• อุณหภูมิปกติ " + f1_(L.temp_min) + " - " + f1_(L.temp_max) + " °C (ต่ำกว่า = TEMP LOW, สูงกว่า = TEMP HIGH)",
    "• ความชื้นปกติไม่เกิน " + f1_(L.hum_limit) + " % (สูงกว่า = HUMIDITY HIGH)"
  ];
}

// ── Explanation blocks (written to the right of each table) ─────────────────

function keepText_() {
  return KEEP_MONTHS > 0 ? KEEP_MONTHS + " เดือน (รวมเดือนปัจจุบัน)" : "ไม่จำกัด (ไม่ลบ)";
}

function readingsNotes_() {
  const L = getLimits_();
  return [
    "คำอธิบาย: ค่าที่อ่านได้จากอุปกรณ์ (ทุกค่าที่ระบบหลักบันทึก)",
    "• 1 แถว = ค่าที่บันทึก 1 ครั้งของอุปกรณ์ 1 ตัว บันทึกทุก " + dur_(L.log_interval) + " และบันทึกทันทีเมื่อสถานะเปลี่ยน",
    "• ชื่ออุปกรณ์ = ชื่อที่ตั้งใน .env (ตรงกับ Location ในข้อความ LINE/Telegram) ควรตั้งไม่ซ้ำกัน",
    "• ชีตแยกรายวัน ชื่อ Readings_ปี-เดือน-วัน เวลาแสดงตาม timezone ของ Spreadsheet (ควรเป็น Asia/Bangkok)",
    "• เก็บชีตรายวันเฉพาะเดือนปัจจุบัน เมื่อขึ้นเดือนใหม่ ชีตรายวันของเดือนเก่าจะถูกรวมเป็นชีตเดียว ชื่อ ปี-เดือน (เช่น 2026-10)",
    "• ชีต ปี-เดือน เก็บย้อนหลัง " + keepText_() + " เก่ากว่านั้นจะถูกลบอัตโนมัติ",
    "• พื้นหลังสลับเหลืองอ่อน/เหลืองเข้ม ทีละชุดข้อมูลที่ส่งเข้ามา",
    "• OFFLINE บันทึกหลังอ่านไม่ได้ต่อเนื่องประมาณ " + dur_(L.offline_after) + " (ยืนยันก่อนบันทึก) และไม่มีค่าอุณหภูมิ/ความชื้น",
    ""
  ].concat(limitsLines_(), [
    "",
    "สถานะใน Readings (ระบบหลักเป็นผู้กำหนด):",
    "• OK = ปกติ (สีเขียว)",
    "• TEMP LOW = อุณหภูมิต่ำกว่าเกณฑ์ (สีน้ำเงิน)",
    "• TEMP HIGH = อุณหภูมิสูงกว่าเกณฑ์ (สีแดง)",
    "• HUMIDITY HIGH = ความชื้นสูงกว่าเกณฑ์ (สีน้ำตาลเข้ม)",
    "• OFFLINE = อุปกรณ์ไม่ส่งสัญญาณ (สีส้ม)",
    "• ผิดปกติหลายอย่างพร้อมกันคั่นด้วยจุลภาค เช่น TEMP LOW, HUMIDITY HIGH (สีตามลำดับ OFFLINE > TEMP HIGH > TEMP LOW > HUMIDITY HIGH)"
  ]);
}

function reportNotes_() {
  const L = getLimits_();
  return [
    "คำอธิบาย: เหตุการณ์ผิดปกติของวันนี้ (สรุปจากชีต Readings)",
    "• เรียงใหม่ล่าสุดไว้บนสุด พื้นเหลือง = แถวที่เพิ่มในการอัปเดตล่าสุด",
    "• บันทึกเมื่อสถานะของอุปกรณ์เปลี่ยนเท่านั้น (ระบบหลักแจ้งเตือนซ้ำทุก " + dur_(L.repeat_interval) + " ขณะยังผิดปกติ แต่ชีตนี้ไม่บันทึกซ้ำ)",
    "• แสดงเฉพาะของวันนี้ ล้างอัตโนมัติเมื่อขึ้นวันใหม่ (เมื่อมีข้อมูลเข้า หรือเมื่อตัวตั้งเวลารายชั่วโมงทำงาน)",
    "• ย้อนหลังดูที่ชีต Readings_ ของแต่ละวัน (เดือนเก่าดูที่ชีต ปี-เดือน)",
    "• OFFLINE / ONLINE ระบบหลักไม่ส่งแจ้งเตือน LINE/Telegram ดูได้ที่ชีตนี้เท่านั้น",
    ""
  ].concat(limitsLines_(), [
    "",
    "สถานะ (ตรงกับหัวข้อแจ้งเตือนของระบบหลัก):",
    "• TEMP LOW = TEMPERATURE TOO LOW อุณหภูมิต่ำกว่าเกณฑ์ (สีน้ำเงิน)",
    "• TEMP HIGH = TEMPERATURE TOO HIGH อุณหภูมิสูงกว่าเกณฑ์ (สีแดง)",
    "• HUMIDITY HIGH = HUMIDITY TOO HIGH ความชื้นสูงกว่าเกณฑ์ (สีน้ำตาลเข้ม)",
    "• TEMP RECOVERED / HUMIDITY RECOVERED = กลับมาปกติ (สีเขียว)",
    "• OFFLINE = ไม่ส่งสัญญาณ (สีส้ม) | ONLINE = กลับมาออนไลน์ (สีเขียว)",
    "• ถ้าอุณหภูมิเปลี่ยนจากต่ำเป็นสูงโดยตรง จะบันทึก TEMP HIGH ทันที ไม่มี RECOVERED คั่น"
  ]);
}

function summaryNotes_() {
  const L = getLimits_();
  return [
    "คำอธิบาย: สรุปอุณหภูมิ/ความชื้นของแต่ละอุปกรณ์ รวมรายวัน รายสัปดาห์ รายเดือนไว้ในชีตเดียว",
    "• 1 แถว = 1 อุปกรณ์ใน 1 ช่วงเวลา เรียง รายวัน → รายสัปดาห์ → รายเดือน (ช่วงที่ใหม่กว่าอยู่บน)",
    "• รายวัน (พื้นเขียว): เฉพาะวันนี้ ล้างอัตโนมัติเมื่อขึ้นวันใหม่ (ย้อนหลังดูที่ชีต Readings_ ของวันนั้น)",
    "• รายสัปดาห์ (พื้นเหลืองอ่อน/เหลืองเข้มสลับกันทีละสัปดาห์): จันทร์ ~ อาทิตย์ นับเฉพาะวันที่อยู่ในเดือนปัจจุบัน",
    "   สัปดาห์ที่คาบเกี่ยวสองเดือนจะถูกตัดที่วันที่ 1 และล้างทั้งหมดเมื่อขึ้นเดือนใหม่",
    "• รายเดือน (พื้นฟ้าอ่อน/ฟ้าเข้มสลับกันทีละเดือน): เก็บย้อนหลัง " + keepText_() + " เก่ากว่านั้นจะถูกลบ",
    "• ชื่อเดือนเป็นรูปแบบ ปี-เดือน เช่น 2026-11 ตรงกับชื่อชีตข้อมูลดิบของเดือนที่ผ่านมา",
    "• สรุปจากชีต Readings (ตัวอย่างที่ระบบหลักบันทึกไว้) ต่ำสุด/สูงสุด/เฉลี่ยไม่รวมแถว OFFLINE ที่ไม่มีค่า",
    "• ค่าที่เกินเกณฑ์ซึ่งระบบหลักอ่านพบจะถูกบันทึกทันที แต่การแกว่งในช่วงปกติระหว่างรอบบันทึกอาจไม่ปรากฏในค่าต่ำสุด/สูงสุด",
    "• (ครั้ง) = จำนวนเหตุการณ์ นับ 1 ครั้งเมื่ออุปกรณ์เปลี่ยนจากปกติเป็นสถานะนั้น (แถวที่บันทึกซ้ำทุก " + dur_(L.log_interval) + " ระหว่างเหตุการณ์เดียวกันไม่นับซ้ำ)",
    "• เหตุการณ์ที่เกิดอยู่แล้วตอนเริ่มช่วงเวลา (เช่น ข้ามเที่ยงคืน) นับ 1 ครั้งในช่วงนั้น ระยะเวลาที่แน่นอนดูได้จากชีต Readings",
    "• สถานะผิดปกติหลายอย่างพร้อมกัน (เช่น TEMP LOW, HUMIDITY HIGH) นับแยกตามแต่ละคอลัมน์",
    "• อัปเดตทุกชั่วโมงโดยตัวตั้งเวลา (ต้องรัน installTriggers หนึ่งครั้ง) และอัปเดตอีกครั้งประมาณ 1 นาทีหลังได้ข้อมูลแรกของวันใหม่",
    "• ช่วงเวลาปัจจุบัน (วัน/สัปดาห์/เดือนนี้) เป็นข้อมูลถึงการอัปเดตล่าสุดเท่านั้น อาจช้าได้ถึง 1 ชั่วโมง",
    ""
  ].concat(limitsLines_(), [
    "",
    "ความหมายของสถานะ:",
    "• TEMP HIGH / TEMP LOW = อุณหภูมิสูง / ต่ำกว่าเกณฑ์",
    "• HUMIDITY HIGH = ความชื้นสูงกว่าเกณฑ์",
    "• OFFLINE = อุปกรณ์ไม่ส่งสัญญาณ"
  ]);
}

// ── Web app entry ───────────────────────────────────────────────────────────

function doGet() {
  return json_({ ok: true, service: "tuya-pharmacy-monitor" });
}

function doPost(e) {
  try {
    const req = JSON.parse(e.postData.contents);
    if (!isAuthorized_(req.token)) return json_({ ok: false, error: "unauthorized" });
    const result = withLock_(function () {
      switch (req.action) {
        case "setup":  return setup_(req);
        case "append": return append_(req);
        default: throw new Error("unknown action");
      }
    });
    return json_(result);
  } catch (err) {
    return json_({ ok: false, error: String(err && err.message ? err.message : err) });
  }
}

function setup_(req) {
  if (req.devices !== undefined) {
    if (!Array.isArray(req.devices)) throw new Error("Invalid devices");
    req.devices.forEach(function (d) {
      if (!d || typeof d.id !== "string" || typeof d.name !== "string") throw new Error("Invalid device");
    });
  }
  if (req.limits !== undefined) saveLimits_(req.limits);
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  setupSheets_(ss);
  return { ok: true, spreadsheet: ss.getName() };
}

function append_(req) {
  const batchId = req.batch_id;
  if (batchId !== undefined && (typeof batchId !== "string" || batchId.length > 64)) {
    throw new Error("Invalid batch_id");
  }
  const cache = CacheService.getScriptCache();
  const cacheKey = batchId ? "batch:" + String(req.sheet || "") + ":" + batchId : null;
  if (cacheKey && cache.get(cacheKey)) return { ok: true, written: 0, duplicate: true };

  if (!Array.isArray(req.rows) || req.rows.length === 0 || req.rows.length > MAX_ROWS) {
    throw new Error("Invalid rows");
  }
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let written;
  if (req.sheet === READINGS_PREFIX) written = appendReadings_(ss, req.rows, batchId);
  else if (req.sheet === "Events") written = 0; // acknowledged only: Readings already carry every state change
  else throw new Error("Unknown sheet");

  if (cacheKey) cache.put(cacheKey, "1", DEDUP_TTL);
  noteAppend_();
  return { ok: true, written: written };
}

// ── Readings ────────────────────────────────────────────────────────────────

function appendReadings_(ss, rows, batchId) {
  const tz = ss.getSpreadsheetTimeZone();
  const cache = CacheService.getScriptCache();
  const byDay = {}; // sheetName -> rows (a batch crossing midnight is split correctly)
  const alertsByDay = {};

  // Validate everything BEFORE writing, so a bad row never leaves a half-written batch.
  rows.forEach(function (row) {
    if (!Array.isArray(row) || row.length !== READINGS_HEADER.length) {
      throw new Error("Each row needs " + READINGS_HEADER.length + " columns");
    }
    const ts = new Date(row[0]);
    if (isNaN(ts.getTime())) throw new Error("Invalid timestamp");
    const v = [ts, str_(row[1]), str_(row[2]), num_(row[3]), num_(row[4]), statusText_(row[5])];
    const name = readingsName_(ts, tz);
    (byDay[name] = byDay[name] || []).push(v);
    (alertsByDay[name] = alertsByDay[name] || []).push([ts, v[1], v[3], v[4], v[5]]);
  });

  const alerts = [];
  Object.keys(byDay).forEach(function (name) {
    // Per-day marker: if this request fails half-way (e.g. day 2 of a batch that crosses
    // midnight) the client retries the whole batch and days already written are skipped.
    const dayKey = batchId ? "batchday:" + batchId + ":" + name : null;
    if (dayKey && cache.get(dayKey)) return;

    const sheet = ensureSheet_(ss, readingsSpec_(name), false);
    const values = byDay[name];
    const start = lastRow_(sheet) + 1;
    growTo_(sheet, start + values.length - 1);

    const range = sheet.getRange(start, 1, values.length, READINGS_HEADER.length);
    range.setNumberFormats(values.map(function () { return READINGS_FORMATS; }));
    range.setValues(values);
    if (dayKey) cache.put(dayKey, "1", DEDUP_TTL); // data is in: never write it twice
    alerts.push.apply(alerts, alertsByDay[name]);

    // Cosmetic only: a formatting failure must NOT fail the batch (the retry would duplicate rows).
    try {
      colorBatchBackground_(sheet, start, values.length);
      const statusRange = sheet.getRange(start, 6, values.length, 1);
      statusRange.setFontColors(values.map(function (v) { return [colorOf_(v[5])]; }));
      statusRange.setFontWeights(values.map(function () { return ["bold"]; }));
    } catch (err) {
      console.error("Formatting failed (data written): " + err);
    }
  });

  // Readings are already stored. A Report failure must NOT fail the batch,
  // otherwise the client retries the same batch and Readings rows get duplicated.
  try {
    pushReport_(ss, alerts);
  } catch (err) {
    console.error("Report update failed: " + err);
  }

  // First data of a new day: refresh the summaries shortly (separate trigger, so this request stays fast).
  try {
    ensureDailyRun_(tz);
  } catch (err) {
    console.error("Summary scheduling failed: " + err);
  }
  return rows.length;
}

// ── Report (today's alerts only, state-change only, newest on top) ──────────

/**
 * items: [Date, name, temp, hum, status] from Readings.
 * Per-device state {temp, hum, off} is rebuilt by replaying today's Report rows, so a row is written
 * only when the state really changes. Rows not dated today are ignored (late backlog from yesterday).
 * The whole table is rewritten newest-first; rows from this update get a highlight background.
 */
function pushReport_(ss, items) {
  clearReportIfNewDay_(ss);
  const tz = ss.getSpreadsheetTimeZone();
  const today = Utilities.formatDate(new Date(), tz, J_DATE);
  const sheet = ensureSheet_(ss, reportSpec_(), false);
  const n = REPORT_HEADER.length;

  const old = readReport_(sheet);
  const states = replay_(old);

  const fresh = [];
  items.forEach(function (it) {
    const name = it[1];
    if (!name || Utilities.formatDate(it[0], tz, J_DATE) !== today) return;
    applyReading_(stateOf_(states, name), it[4], function (text) {
      fresh.push([it[0], name, it[2], it[3], text]);
    });
  });
  if (fresh.length === 0) return 0;

  // chronological (stable sort), then reverse -> newest first
  const all = old.map(function (r) { return { r: r, isNew: false }; })
    .concat(fresh.map(function (r) { return { r: r, isNew: true }; }));
  all.sort(function (a, b) { return a.r[0] - b.r[0]; });
  all.reverse();

  const vals = all.map(function (x) { return x.r; });
  growTo_(sheet, vals.length + 1);
  const body = sheet.getRange(2, 1, vals.length, n);
  body.setNumberFormats(vals.map(function () { return REPORT_FORMATS; }));
  body.setValues(vals);
  body.setFontColors(vals.map(function (r) { const c = colorOf_(r[4]); return [c, c, c, c, c]; }));
  body.setBackgrounds(all.map(function (x) {
    const bg = x.isNew ? NEW_ROW_BG : "#FFFFFF";
    return [bg, bg, bg, bg, bg];
  }));

  writeCurrentState_(ss, sheet, states, vals[0][0]);
  return fresh.length;
}

function readReport_(sheet) {
  const lastR = lastRow_(sheet);
  if (lastR < 2) return [];
  return sheet.getRange(2, 1, lastR - 1, REPORT_HEADER.length).getValues()
    .filter(function (r) { return r[0] instanceof Date; })
    .sort(function (a, b) { return a[0] - b[0]; }); // oldest -> newest
}

function replay_(rows) {
  const states = {};
  rows.forEach(function (r) {
    const nm = str_(r[1]);
    if (nm) applyEvent_(stateOf_(states, nm), r[4], null);
  });
  return states;
}

function stateOf_(states, name) {
  return states[name] || (states[name] = { temp: "", hum: false, off: false });
}

function setTemp_(s, val, emit) {          // val: "" | "TEMP LOW" | "TEMP HIGH"
  if (s.temp === val) return;
  if (emit) emit(val || "TEMP RECOVERED"); // low <-> high jump is logged as the new level
  s.temp = val;
}

function setHum_(s, on, emit) {
  if (s.hum === on) return;
  if (emit) emit(on ? "HUMIDITY HIGH" : "HUMIDITY RECOVERED");
  s.hum = on;
}

function setOff_(s, on, emit) {
  if (s.off === on) return;
  if (emit) emit(on ? "OFFLINE" : "ONLINE");
  s.off = on;
}

/** A Readings status describes the full current state of one device. */
function applyReading_(s, text, emit) {
  const t = flagsOf_(text).filter(function (x) { return KNOWN_READING.indexOf(x) >= 0; });
  if (t.length === 0) return;
  const has = function (x) { return t.indexOf(x) >= 0; };
  const off = has("OFFLINE");
  setOff_(s, off, emit);
  if (off) return; // offline: temperature/humidity state is unknown, keep as is
  setTemp_(s, has("TEMP HIGH") ? "TEMP HIGH" : has("TEMP LOW") ? "TEMP LOW" : "", emit);
  setHum_(s, has("HUMIDITY HIGH"), emit);
}

/** Replays an existing Report row (one state change) into the device state. emit is null here. */
function applyEvent_(s, text, emit) {
  flagsOf_(text).forEach(function (t) {
    switch (t) {
      case "TEMP HIGH":
      case "TEMP LOW":           setTemp_(s, t, emit); break;
      case "TEMP RECOVERED":     setTemp_(s, "", emit); break;
      case "HUMIDITY HIGH":      setHum_(s, true, emit); break;
      case "HUMIDITY RECOVERED": setHum_(s, false, emit); break;
      case "OFFLINE":            setOff_(s, true, emit); break;
      case "ONLINE":             setOff_(s, false, emit); break;
    }
  });
}

function clearReportIfNewDay_(ss) {
  const sheet = ss.getSheetByName(REPORT_SHEET);
  if (!sheet) return;
  const lastR = lastRow_(sheet);
  if (lastR < 2) return;
  const tz = ss.getSpreadsheetTimeZone();
  let newest = 0;
  sheet.getRange(2, 1, lastR - 1, 1).getValues().forEach(function (r) {
    if (r[0] instanceof Date && r[0].getTime() > newest) newest = r[0].getTime();
  });
  if (newest > 0 &&
      Utilities.formatDate(new Date(newest), tz, J_DATE) !== Utilities.formatDate(new Date(), tz, J_DATE)) {
    sheet.getRange(2, 1, lastR - 1, REPORT_HEADER.length).clearContent().setBackground("#FFFFFF");
    writeCurrentState_(ss, sheet, {}, null);
  }
}

function stateLabel_(s) {
  if (s.off) return "OFFLINE";
  const f = [];
  if (s.temp) f.push(s.temp);
  if (s.hum) f.push("HUMIDITY HIGH");
  return f.length ? f.join(", ") : "ปกติ";
}

function reportBlockStart_() { return reportNotes_().length + 2; }

/** "Current state" block under the notes (same column). Derived from Report rows. */
function writeCurrentState_(ss, sheet, states, newestTs) {
  const col = REPORT_HEADER.length + 2;
  const start = reportBlockStart_();
  const tz = ss.getSpreadsheetTimeZone();
  const names = Object.keys(states).sort();
  const lines = [], colors = [];

  if (names.length) {
    lines.push("สถานะล่าสุดของอุปกรณ์ที่มีเหตุการณ์วันนี้ (ตามเหตุการณ์ล่าสุดเวลา " +
      (newestTs ? Utilities.formatDate(newestTs, tz, "HH:mm:ss") : "-") + ")");
    colors.push(["#202124"]);
    names.forEach(function (nm) {
      const label = stateLabel_(states[nm]);
      lines.push("• " + nm + ": " + label);
      colors.push([label === "ปกติ" ? "#137333" : colorOf_(label)]);
    });
    lines.push("อุปกรณ์ที่ไม่อยู่ในรายการ = ไม่มีเหตุการณ์ผิดปกติวันนี้");
    colors.push(["#5F6368"]);
  } else {
    lines.push("ยังไม่มีเหตุการณ์ผิดปกติวันนี้ (อุปกรณ์ทุกตัวปกติ หรือยังไม่มีข้อมูล)");
    colors.push(["#202124"]);
  }

  growTo_(sheet, start + lines.length);
  clearCurrentState_(sheet);
  const rng = sheet.getRange(start, col, lines.length, 1);
  rng.setValues(lines.map(function (l) { return [l]; })).setFontWeight("normal");
  rng.setFontColors(colors);
  sheet.getRange(start, col).setFontWeight("bold");
}

function clearCurrentState_(sheet) {
  const start = reportBlockStart_();
  const max = sheet.getMaxRows();
  if (max >= start) sheet.getRange(start, REPORT_HEADER.length + 2, max - start + 1, 1).clearContent();
}

/** Rebuild the state block from the Report rows (used after setup rewrote the notes column). */
function refreshReportBlock_(ss) {
  clearReportIfNewDay_(ss);
  const sheet = ss.getSheetByName(REPORT_SHEET);
  if (!sheet) return;
  const rows = readReport_(sheet);
  writeCurrentState_(ss, sheet, replay_(rows), rows.length ? rows[rows.length - 1][0] : null);
}

// ── Summary (day / week / month in one sheet) ───────────────────────────────

function generateDailySummary(date) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tz = ss.getSpreadsheetTimeZone();
  const d = date instanceof Date ? date : new Date();
  const label = Utilities.formatDate(d, tz, J_DATE);
  const stats = aggregate_(ss, [readingsName_(d, tz)]);
  upsertSummary_(ss, T_DAY, label, toRows_(T_DAY, label, stats));
}

function generateWeeklySummary(date) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tz = ss.getSpreadsheetTimeZone();
  const d = date instanceof Date ? date : new Date();
  const week = weekRange_(d, tz);
  upsertSummary_(ss, T_WEEK, week.label, toRows_(T_WEEK, week.label, aggregate_(ss, week.names)));
}

function generateMonthlySummary(date) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tz = ss.getSpreadsheetTimeZone();
  const d = date instanceof Date ? date : new Date();
  monthlySummaryFor_(ss, Utilities.formatDate(d, tz, J_MONTH));
}

/** Month = day sheets of that month + the archive sheet "YYYY-MM" (if the month was already merged). */
function monthlySummaryFor_(ss, month) {
  const prefix = READINGS_PREFIX + "_" + month + "-";
  const names = ss.getSheets().map(function (s) { return s.getName(); })
    .filter(function (n) { return n === month || n.indexOf(prefix) === 0; });
  upsertSummary_(ss, T_MONTH, month, toRows_(T_MONTH, month, aggregate_(ss, names)));
}

/** Monday..Sunday around d, clipped to d's month. Label "2026-11-02 ~ 2026-11-08". */
function weekRange_(d, tz) {
  const month = Utilities.formatDate(d, tz, J_MONTH);
  const monday = mondayOf_(d, tz);
  const days = [];
  for (let i = 0; i < 7; i++) {
    const day = Utilities.formatDate(addDays_(monday, i), tz, J_DAY);
    if (day.slice(0, 7) === month) days.push(day);
  }
  return {
    label: days[0] + " ~ " + days[days.length - 1],
    names: days.map(function (day) { return READINGS_PREFIX + "_" + day; })
  };
}

/** Hourly trigger target (and one-shot after the first data of a new day). */
function runSummaries() {
  withLock_(refreshAllSummaries_);
}

function refreshAllSummaries_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tz = ss.getSpreadsheetTimeZone();
  clearReportIfNewDay_(ss);

  const now = new Date();
  const thisMonth = Utilities.formatDate(now, tz, J_MONTH);
  generateDailySummary(now);                 // only today is kept

  // yesterday + today: covers the week / month that just ended at midnight
  const done = {};
  [addDays_(now, -1), now].forEach(function (d) {
    const month = Utilities.formatDate(d, tz, J_MONTH);
    if (month === thisMonth) {               // weeks of older months are no longer shown
      const w = weekRange_(d, tz).label;
      if (!done["w" + w]) { generateWeeklySummary(d); done["w" + w] = true; }
    }
    if (!done["m" + month]) { monthlySummaryFor_(ss, month); done["m" + month] = true; }
  });

  maintainRetention_(ss, tz);
}

/** Merge finished months into "YYYY-MM", delete expired archives, drop out-of-date Summary rows. */
function maintainRetention_(ss, tz) {
  archiveOldMonths_(ss, tz);
  pruneArchives_(ss, tz);
  upsertSummary_(ss, null, null, []);        // day / week / month reset even when no new data came in
}

/** Manual: rebuild the Summary from every existing Readings_ / YYYY-MM sheet. Run once after updating this script. */
function rebuildAllSummaries() {
  withLock_(function () {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const tz = ss.getSpreadsheetTimeZone();
    const now = new Date();
    const thisMonth = Utilities.formatDate(now, tz, J_MONTH);

    const days = [];
    const months = {};
    ss.getSheets().forEach(function (s) {
      const name = s.getName();
      const m = /^Readings_(\d{4}-\d{2}-\d{2})$/.exec(name);
      if (m) { days.push(m[1]); months[m[1].slice(0, 7)] = true; }
      else if (/^\d{4}-\d{2}$/.test(name)) months[name] = true;
    });

    Object.keys(months).sort().forEach(function (m) { monthlySummaryFor_(ss, m); });

    const done = {};
    days.sort().forEach(function (ds) {
      if (ds.slice(0, 7) !== thisMonth) return;
      const d = Utilities.parseDate(ds, tz, J_DAY);
      const w = weekRange_(d, tz).label;
      if (!done[w]) { generateWeeklySummary(d); done[w] = true; }
    });
    generateDailySummary(now);
    maintainRetention_(ss, tz);
  });
}

/** Run ONCE from the editor. */
function installTriggers() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    const h = t.getHandlerFunction();
    if (h === "runSummaries" || h === "checkStaleData") ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger("runSummaries").timeBased().everyHours(1).create();
  ScriptApp.newTrigger("checkStaleData").timeBased().everyMinutes(10).create();
}

/** Remember when the Python system last delivered data; clear an outstanding "no data" alert. */
function noteAppend_() {
  try {
    const props = PropertiesService.getScriptProperties();
    props.setProperty(PROP_LAST_APPEND, String(Date.now()));
    if (props.getProperty(PROP_STALE_SENT) === "1") {
      props.deleteProperty(PROP_STALE_SENT);
      mailOwner_("[Tuya Monitor] Data is arriving again",
                 "Readings are being received again from the monitoring system.");
    }
  } catch (err) {
    console.error("noteAppend_ failed: " + err);
  }
}

/**
 * Dead-man's switch (every 10 min trigger): the Python monitor cannot report its own death
 * (PC off, crash, no internet), so this script e-mails the owner when no data has arrived.
 * Run installTriggers once after deploying; the first run asks for permission to send mail.
 * Optional: Script property ALERT_EMAIL = address (default: the script owner).
 */
function checkStaleData() {
  const props = PropertiesService.getScriptProperties();
  const last = Number(props.getProperty(PROP_LAST_APPEND)) || 0;
  if (!last) return; // never received data yet (not set up)
  const minutes = (Date.now() - last) / 60000;
  // At least one row per device arrives every log_interval, so allow 3 intervals (never below the minimum).
  const limitMin = Math.max(STALE_AFTER_MIN, Math.ceil(getLimits_().log_interval * 3 / 60));
  if (minutes < limitMin || props.getProperty(PROP_STALE_SENT) === "1") return;
  const tz = SpreadsheetApp.getActiveSpreadsheet().getSpreadsheetTimeZone();
  mailOwner_(
    "[Tuya Monitor] NO DATA for " + Math.round(minutes) + " min",
    "The monitoring system has not sent any readings since " +
    Utilities.formatDate(new Date(last), tz, "dd/MM/yyyy HH:mm:ss") +
    ".\nCheck the PC, the internet connection and the Python monitor NOW: " +
    "temperatures are not being monitored."
  );
  props.setProperty(PROP_STALE_SENT, "1"); // one e-mail per outage
}

function mailOwner_(subject, body) {
  const props = PropertiesService.getScriptProperties();
  const to = props.getProperty("ALERT_EMAIL") || Session.getEffectiveUser().getEmail();
  if (!to) throw new Error("No e-mail address for alerts");
  MailApp.sendEmail(to, subject, body);
}

// ── New-day refresh (so the Summary does not wait for the hourly trigger) ───

/** Called after every Readings batch; schedules ONE refresh per calendar day. */
function ensureDailyRun_(tz) {
  const props = PropertiesService.getScriptProperties();
  const today = Utilities.formatDate(new Date(), tz, J_DAY);
  if (props.getProperty(PROP_LAST_DAY) === today) return;
  if (scheduleSummaryRun_()) props.setProperty(PROP_LAST_DAY, today); // retried on the next batch if it failed
}

function scheduleSummaryRun_() {
  try {
    const exists = ScriptApp.getProjectTriggers().some(function (t) {
      return t.getHandlerFunction() === "runSummariesOnce";
    });
    if (!exists) ScriptApp.newTrigger("runSummariesOnce").timeBased().after(60 * 1000).create();
    return true;
  } catch (err) {
    console.error("schedule failed: " + err);
    return false;
  }
}

/** One-shot trigger target. Removes its own trigger afterwards. */
function runSummariesOnce() {
  try {
    runSummaries();
  } finally {
    ScriptApp.getProjectTriggers().forEach(function (t) {
      if (t.getHandlerFunction() === "runSummariesOnce") ScriptApp.deleteTrigger(t);
    });
  }
}

// ── Aggregation ─────────────────────────────────────────────────────────────

/**
 * Per device and period. Min/max/avg use every row. The "(ครั้ง)" counters count EVENTS: one count each
 * time a device goes from normal to TEMP HIGH / TEMP LOW / HUMIDITY HIGH / OFFLINE (rows are processed
 * in time order, so the repeated rows logged every log_interval during one alarm count only once).
 * An alarm that is already active when a period starts counts once in that period.
 */
function aggregate_(ss, sheetNames) {
  const stats = {};
  const prev = {}; // device -> flags of its previous row
  sheetNames.slice().sort().forEach(function (n) { // names sort chronologically ("YYYY-MM" archive first)
    const sh = ss.getSheetByName(n);
    if (!sh) return;
    const lastR = lastRow_(sh);
    if (lastR < 2) return;
    const time = function (r) { return r[0] instanceof Date ? r[0].getTime() : 0; };
    const rows = sh.getRange(2, 1, lastR - 1, READINGS_HEADER.length).getValues()
      .filter(function (r) { return str_(r[1]) !== ""; })
      .sort(function (a, b) { return time(a) - time(b); });
    rows.forEach(function (r) {
      const name = str_(r[1]);
      const s = stats[name] || (stats[name] = {
        min: Infinity, max: -Infinity, tSum: 0, tN: 0, hSum: 0, hN: 0, high: 0, low: 0, hum: 0, off: 0
      });
      const p = prev[name] || (prev[name] = { high: false, low: false, hum: false, off: false });
      const t = num_(r[3]), h = num_(r[4]);
      if (t !== "") { s.min = Math.min(s.min, t); s.max = Math.max(s.max, t); s.tSum += t; s.tN++; }
      if (h !== "") { s.hSum += h; s.hN++; }
      const f = flagsOf_(r[5]);
      if (f.indexOf("OFFLINE") >= 0) {
        if (!p.off) s.off++;
        p.off = true;            // temperature / humidity state is unknown while offline: keep it
      } else {
        p.off = false;
        const high = f.indexOf("TEMP HIGH") >= 0;
        const low = f.indexOf("TEMP LOW") >= 0;
        const hum = f.indexOf("HUMIDITY HIGH") >= 0;
        if (high && !p.high) s.high++;
        if (low && !p.low) s.low++;
        if (hum && !p.hum) s.hum++;
        p.high = high; p.low = low; p.hum = hum;
      }
    });
  });
  return stats;
}

function toRows_(type, label, stats) {
  return Object.keys(stats).sort().map(function (name) {
    const s = stats[name];
    return [type, label, name,
      s.tN ? s.min : "", s.tN ? s.max : "",
      s.tN ? s.tSum / s.tN : "", s.hN ? s.hSum / s.hN : "",
      s.high, s.low, s.hum, s.off];
  });
}

// ── Summary sheet: upsert + retention + colours ─────────────────────────────

/**
 * Replace the rows of (type, key) with `rows` (when given), then apply the retention rules
 * and rewrite the whole sheet (it is small: today + this month's weeks + KEEP_MONTHS months).
 * Rows empty => only retention is applied (existing rows of that key are kept).
 */
function upsertSummary_(ss, type, key, rows) {
  const tz = ss.getSpreadsheetTimeZone();
  const sh = ensureSheet_(ss, summarySpec_(), false);
  const n = SUMMARY_HEADER.length;
  const lastR = lastRow_(sh);

  let all = lastR >= 2
    ? sh.getRange(2, 1, lastR - 1, n).getValues().filter(function (r) { return r[0] !== ""; })
    : [];
  if (rows.length) {
    all = all.filter(function (r) { return !(r[0] === type && String(r[1]) === key); });
  }
  all = pruneSummary_(all.concat(rows), tz);
  sortSummary_(all);
  writeSummary_(sh, all, lastR);
}

/** day = today only | week = weeks of the current month | month = last KEEP_MONTHS months. */
function pruneSummary_(rows, tz) {
  const now = new Date();
  const today = Utilities.formatDate(now, tz, J_DATE);
  const month = Utilities.formatDate(now, tz, J_MONTH);
  const cutoff = KEEP_MONTHS > 0 ? shiftMonth_(month, -(KEEP_MONTHS - 1)) : "";
  return rows.filter(function (r) {
    const label = String(r[1]);
    if (r[0] === T_DAY) return label === today;
    if (r[0] === T_WEEK) return label.slice(0, 7) === month;
    if (r[0] === T_MONTH) return !cutoff || label >= cutoff;
    return false;
  });
}

function sortSummary_(rows) {
  rows.sort(function (a, b) {
    const t = TYPE_ORDER[a[0]] - TYPE_ORDER[b[0]];
    if (t) return t;
    const la = String(a[1]), lb = String(b[1]);
    if (la !== lb) return la < lb ? 1 : -1;               // newest period first
    return String(a[2]).localeCompare(String(b[2]));      // then by device name
  });
}

function writeSummary_(sh, rows, oldLast) {
  const n = SUMMARY_HEADER.length;
  const clearTo = Math.max(oldLast, rows.length + 1);
  growTo_(sh, clearTo);
  if (clearTo >= 2) {
    sh.getRange(2, 1, clearTo - 1, n).clearContent().setBackground("#FFFFFF").setFontWeight("normal");
  }
  if (rows.length === 0) return;

  const range = sh.getRange(2, 1, rows.length, n);
  range.setNumberFormats(rows.map(function () { return SUMMARY_FORMATS; }));
  range.setValues(rows);
  range.setBackgrounds(rows.map(function (r) {
    const bg = summaryBg_(r);
    return SUMMARY_FORMATS.map(function () { return bg; });
  }));
  sh.getRange(2, 1, rows.length, 1).setFontWeight("bold");
}

/** Day = green. Week = A/B alternating per week. Month = A/B alternating per month. */
function summaryBg_(row) {
  const label = String(row[1]);
  if (row[0] === T_DAY) return DAY_BG;
  if (row[0] === T_WEEK) return weekIndex_(label.slice(0, 10)) % 2 ? YELLOW_B : YELLOW_A;
  const monthNo = Number(label.slice(0, 4)) * 12 + Number(label.slice(5, 7));
  return monthNo % 2 ? MONTH_BG_B : MONTH_BG_A;
}

/** Monday-based week number of "yyyy-MM-dd" (consecutive weeks differ by 1). */
function weekIndex_(dateStr) {
  const p = dateStr.split("-");
  return Math.floor((Date.UTC(Number(p[0]), Number(p[1]) - 1, Number(p[2])) / 86400000 + 3) / 7);
}

/** "2026-11", -11 -> "2025-12" */
function shiftMonth_(month, delta) {
  const t = Number(month.slice(0, 4)) * 12 + (Number(month.slice(5, 7)) - 1) + delta;
  const y = Math.floor(t / 12);
  const m = t % 12 + 1;
  return y + "-" + (m < 10 ? "0" : "") + m;
}

// ── Raw data archive: Readings_YYYY-MM-DD (old months) -> "YYYY-MM" ─────────

function archiveOldMonths_(ss, tz) {
  const thisMonth = Utilities.formatDate(new Date(), tz, J_MONTH);
  const byMonth = {};
  ss.getSheets().forEach(function (sh) {
    const m = /^Readings_(\d{4}-\d{2})-\d{2}$/.exec(sh.getName());
    if (m && m[1] < thisMonth) (byMonth[m[1]] = byMonth[m[1]] || []).push(sh.getName());
  });
  Object.keys(byMonth).sort().forEach(function (month) {
    try {
      archiveMonth_(ss, month, byMonth[month].sort());
    } catch (err) {
      console.error("archive " + month + " failed (day sheets kept): " + err);
    }
  });
}

/**
 * Copy all rows of a finished month into the sheet "YYYY-MM", check the row count, and only then
 * delete the day sheets. A day sheet that shows up late (backlog after an outage) is merged into
 * the existing archive on the next run.
 */
function archiveMonth_(ss, month, dayNames) {
  monthlySummaryFor_(ss, month);                // final numbers while the sources still exist

  const n = READINGS_HEADER.length;
  const rows = [];
  const readBody = function (sh) {
    const last = lastRow_(sh);
    if (last < 2) return;
    sh.getRange(2, 1, last - 1, n).getValues().forEach(function (r) {
      if (r[0] !== "") rows.push(r);
    });
  };
  const existing = ss.getSheetByName(month);
  if (existing) readBody(existing);
  dayNames.forEach(function (nm) { readBody(ss.getSheetByName(nm)); });
  const time = function (r) { return r[0] instanceof Date ? r[0].getTime() : 0; };
  rows.sort(function (a, b) { return time(a) - time(b); });

  const sh = ensureSheet_(ss, archiveSpec_(month), false);
  const oldLast = lastRow_(sh);
  growTo_(sh, Math.max(oldLast, rows.length + 1));
  // No clearContent here: `rows` already contains every existing archive row, so it is never
  // shorter than the old content and is simply written over it (a timeout cannot empty the archive).
  if (rows.length) {
    READINGS_FORMATS.forEach(function (f, i) { sh.getRange(2, i + 1, rows.length, 1).setNumberFormat(f); });
    sh.getRange(2, 1, rows.length, n).setValues(rows);
    const status = sh.getRange(2, 6, rows.length, 1);
    status.setFontColors(rows.map(function (r) { return [colorOf_(r[5])]; }));
    status.setFontWeights(rows.map(function () { return ["bold"]; }));
  }
  if (lastRow_(sh) - 1 !== rows.length) throw new Error("row count mismatch");

  dayNames.forEach(function (nm) { ss.deleteSheet(ss.getSheetByName(nm)); });
}

/** Delete "YYYY-MM" archives older than KEEP_MONTHS months (current month counts as the first). */
function pruneArchives_(ss, tz) {
  if (KEEP_MONTHS <= 0) return;
  const cutoff = shiftMonth_(Utilities.formatDate(new Date(), tz, J_MONTH), -(KEEP_MONTHS - 1));
  ss.getSheets().forEach(function (sh) {
    const name = sh.getName();
    if (/^\d{4}-\d{2}$/.test(name) && name < cutoff) ss.deleteSheet(sh);
  });
}

// ── Sheet helpers ───────────────────────────────────────────────────────────

function readingsSpec_(name) {
  return { name: name, header: READINGS_HEADER, bg: "#E8EAED", index: 2,
           widths: [150, 200, 180, 120, 110, 200], resetBody: false, notes: readingsNotes_ };
}

function archiveSpec_(month) {
  return { name: month, header: READINGS_HEADER, bg: "#D3D6DB", index: 9999,
           widths: [150, 200, 180, 120, 110, 200], resetBody: false, notes: null };
}

function reportSpec_() {
  return { name: REPORT_SHEET, header: REPORT_HEADER, bg: "#FCE8E6", index: 0,
           widths: [150, 200, 120, 110, 190], resetBody: false, notes: reportNotes_ };
}

function summarySpec_() {
  return { name: SUMMARY_SHEET, header: SUMMARY_HEADER, bg: "#E6F4EA", index: 0,
           widths: [100, 190, 200, 130, 130, 130, 130, 120, 120, 150, 120], resetBody: true,
           notes: summaryNotes_ };
}

/** Run once from the editor (or via client "setup"). Migrates headers and refreshes explanation blocks. */
function setupSheets() {
  setupSheets_(SpreadsheetApp.getActiveSpreadsheet());
}

function setupSheets_(ss) {
  ensureSheet_(ss, reportSpec_(), true);
  ensureSheet_(ss, summarySpec_(), true);
  ensureSheet_(ss, readingsSpec_(readingsName_(new Date(), ss.getSpreadsheetTimeZone())), true);
  removeLegacySummaries_(ss);
  refreshReportBlock_(ss); // notes rewrite wipes the state block column; rebuild it
}

/** Daily_/Weekly_/Monthly_Summary were merged into "Summary" (derived data: rebuildAllSummaries refills it). */
function removeLegacySummaries_(ss) {
  LEGACY_SUMMARY_SHEETS.forEach(function (name) {
    const sh = ss.getSheetByName(name);
    if (sh && ss.getSheets().length > 1) ss.deleteSheet(sh);
  });
}

/**
 * Create sheet if missing; rewrite header if it differs (resetBody wipes the whole sheet on layout change).
 * Explanation block (spec.notes, optional) is (re)written on create / header change / forceNotes.
 */
function ensureSheet_(ss, spec, forceNotes) {
  const n = spec.header.length;
  let sh = ss.getSheetByName(spec.name);
  if (!sh) sh = ss.insertSheet(spec.name, Math.min(spec.index, ss.getSheets().length));
  if (sh.getMaxColumns() < n) sh.insertColumnsAfter(sh.getMaxColumns(), n - sh.getMaxColumns());

  const cur = sh.getRange(1, 1, 1, n).getValues()[0];
  const same = spec.header.every(function (h, i) { return cur[i] === h; });

  if (!same) {
    if (spec.resetBody) sh.clear();                       // content + formats, incl. old notes block
    else sh.getRange(1, 1, 1, sh.getMaxColumns()).clearContent();
    sh.getRange(1, 1, 1, n).setValues([spec.header]).setFontWeight("bold").setBackground(spec.bg);
    sh.setFrozenRows(1);
    spec.widths.forEach(function (w, i) { sh.setColumnWidth(i + 1, w); });
  }
  if (spec.notes && (!same || forceNotes)) writeNotes_(sh, n + 2, spec.notes());
  return sh;
}

/** Explanation block in the empty area right of the table (after a 1-column gap). */
function writeNotes_(sh, col, lines) {
  if (sh.getMaxColumns() < col) sh.insertColumnsAfter(sh.getMaxColumns(), col - sh.getMaxColumns());
  growTo_(sh, lines.length);
  sh.getRange(1, col, sh.getMaxRows(), 1).clearContent();
  const rng = sh.getRange(1, col, lines.length, 1);
  rng.setValues(lines.map(function (l) { return [l]; }))
     .setFontColor("#5F6368").setFontWeight("normal")
     .setWrapStrategy(SpreadsheetApp.WrapStrategy.OVERFLOW);
  sh.getRange(1, col).setFontWeight("bold").setFontColor("#202124");
  sh.setColumnWidth(col - 1, 30);
  sh.setColumnWidth(col, NOTE_WIDTH);
}

/** Last row with data in column A (notes live in other columns, so getLastRow() can't be used). */
function lastRow_(sh) {
  const max = sh.getMaxRows();
  const c = sh.getRange(max, 1);
  return c.isBlank() ? c.getNextDataCell(SpreadsheetApp.Direction.UP).getRow() : max;
}

function growTo_(sheet, lastRowNeeded) {
  const max = sheet.getMaxRows();
  if (max < lastRowNeeded) sheet.insertRowsAfter(max, lastRowNeeded - max);
}

function colorBatchBackground_(sheet, startRow, numRows) {
  let color = YELLOW_A;
  if (startRow > 2) {
    const prev = sheet.getRange(startRow - 1, 1).getBackground().toUpperCase();
    if (prev === YELLOW_A.toUpperCase()) color = YELLOW_B;
  }
  sheet.getRange(startRow, 1, numRows, READINGS_HEADER.length).setBackground(color);
}

// ── Utils ───────────────────────────────────────────────────────────────────

function readingsName_(d, tz) {
  return READINGS_PREFIX + "_" + Utilities.formatDate(d, tz, J_DAY);
}

function addDays_(d, n) { return new Date(d.getTime() + n * 86400000); }

function mondayOf_(d, tz) {
  const u = Number(Utilities.formatDate(d, tz, "u")); // 1=Mon .. 7=Sun
  return addDays_(d, -(u - 1));
}

function str_(v) { return v === null || v === undefined ? "" : String(v).trim(); }

function num_(v) {
  if (v === null || v === undefined || v === "") return "";
  const n = typeof v === "number" ? v : parseFloat(v);
  return isFinite(n) ? n : "";
}

/**
 * One status word -> canonical token. Humidity is checked BEFORE "HIGH" so that
 * "HUMIDITY HIGH" never counts as temperature. Also tolerates Python event titles.
 */
function canon_(s) {
  const u = str_(s).toUpperCase();
  if (u === "") return "";
  if (u === "OK") return "OK";
  if (u.indexOf("OFFLINE") >= 0) return "OFFLINE";
  if (u.indexOf("ONLINE") >= 0) return "ONLINE";
  if (u.indexOf("RECOVER") >= 0) return u.indexOf("HUMID") >= 0 ? "HUMIDITY RECOVERED" : "TEMP RECOVERED";
  if (u.indexOf("HUMID") >= 0) return "HUMIDITY HIGH";
  if (u.indexOf("HIGH") >= 0) return "TEMP HIGH";
  if (u.indexOf("LOW") >= 0) return "TEMP LOW";
  return u;
}

/** "TEMP LOW, HUMIDITY HIGH" -> ["TEMP LOW", "HUMIDITY HIGH"] */
function flagsOf_(s) {
  return str_(s).split(",").map(canon_).filter(function (x) { return x !== ""; });
}

/** Canonical display text, identical on every sheet. */
function statusText_(s) { return flagsOf_(s).join(", "); }

function colorOf_(text) {
  const t = flagsOf_(text);
  const has = function (x) { return t.indexOf(x) >= 0; };
  if (has("OFFLINE")) return "#E37400";
  if (has("TEMP HIGH")) return "#C5221F";
  if (has("TEMP LOW")) return "#175CD3";
  if (has("HUMIDITY HIGH")) return "#B54708";
  if (has("OK") || has("TEMP RECOVERED") || has("HUMIDITY RECOVERED") || has("ONLINE")) return "#137333";
  return "#344054";
}

function withLock_(fn) {
  const lock = LockService.getScriptLock();
  lock.waitLock(LOCK_MS);
  try { return fn(); } finally { lock.releaseLock(); }
}

function isAuthorized_(token) {
  const expected = PropertiesService.getScriptProperties().getProperty("API_TOKEN");
  if (!expected || typeof token !== "string" || token.length !== expected.length) return false;
  let diff = 0;
  for (let i = 0; i < expected.length; i++) diff |= expected.charCodeAt(i) ^ token.charCodeAt(i);
  return diff === 0;
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}