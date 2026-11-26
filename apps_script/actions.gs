/**
 * Action log: "ดำเนินการแล้ว" buttons of the guide checklists in Telegram.
 * Separate file of the same Apps Script project (next to scrip.gs): all functions share one scope.
 *
 *   Action          : steps ticked in the current month (1 row = 1 step ticked by 1 person)
 *   Action_YYYY-MM  : Action archive of an old month; deleted after KEEP_MONTHS months
 *
 * Events row from the Python system: [ts, location, device_id, "STEP_DONE", temp, hum, detail]
 *   detail = "<alarm title> | <guide title> | ข้อ <n>: <step text> | ทำโดย <name> | ตำแหน่ง: <position>"
 * Hooks in scrip.gs: appendAcks_ (-> appendSteps_), classifySheet_, setupSheets_, maintainRetention_.
 * Constants that depend on scrip.gs are read inside functions only (file load order is not guaranteed).
 */

const ACTION_SHEET = "Action";
const ACTION_ARCHIVE_PREFIX = ACTION_SHEET + "_";
const ACTION_ARCHIVE_RE = /^Action_(\d{4}-\d{2})$/;
const ACTION_COLOR = "#FBBC04";
const ACTION_ARCHIVE_COLOR = "#FDE293";
const ACTION_HEADER = ["วัน-เวลาที่ดำเนินการ", "ชื่ออุปกรณ์", "รหัสอุปกรณ์", "เหตุการณ์", "หัวข้อข้อควรปฏิบัติ",
                       "ข้อที่", "ขั้นตอน", "ผู้ดำเนินการ", "ตำแหน่ง", "อุณหภูมิ (°C)", "ความชื้น (%)"];
const ACTION_WIDTHS = [150, 200, 180, 200, 260, 60, 420, 200, 160, 110, 100];

function actionFormats_() { return [TS_FORMAT, "@", "@", "@", "@", "0", "@", "@", "@", "0.0", "0.0"]; }

function actionNotes_() {
  return [
    "คำอธิบาย: ประวัติการกดปุ่ม \"ดำเนินการแล้ว\" ในแต่ละข้อของข้อควรปฏิบัติใน Telegram (ระบบหลักต้องตั้ง STEP_ENABLED=1)",
    "• 1 แถว = 1 ขั้นตอน ที่มีคนกด \"ดำเนินการแล้ว\" 1 ครั้ง (ข้อที่กดแล้ว คนอื่นกดซ้ำไม่ได้ จึงไม่มีแถวซ้ำ)",
    "• เหตุการณ์ = หัวข้อแจ้งเตือนที่ใช้ทำรายการนี้ | หัวข้อ = เบื้องต้น / ไฟฟ้าดับไม่เกิน 1 ชั่วโมง / ไฟฟ้าดับเกิน 1 ชั่วโมง / ตู้เย็นเสีย",
    "• ผู้ดำเนินการ = ชื่อบัญชี Telegram | ตำแหน่ง = จับคู่จาก TELEGRAM_STAFF ใน .env (ถ้ายังไม่ลงทะเบียนจะแสดง ไม่ระบุตำแหน่ง)",
    "• วัน-เวลา = เวลาที่ระบบหลักบันทึก อาจช้ากว่าเวลากดจริงได้ไม่เกิน 1 รอบการอ่านเซ็นเซอร์",
    "• ชีตนี้เก็บเฉพาะเดือนปัจจุบัน เมื่อขึ้นเดือนใหม่ แถวของเดือนเก่าจะถูกย้ายไปชีต " + ACTION_ARCHIVE_PREFIX + "ปี-เดือน (เช่น " + ACTION_ARCHIVE_PREFIX + "2026-10)",
    "• ชีต " + ACTION_ARCHIVE_PREFIX + "ปี-เดือน เก็บย้อนหลัง " + keepText_() + " เก่ากว่านั้นจะถูกลบอัตโนมัติ"
  ];
}

function actionSpec_() {
  return { name: ACTION_SHEET, header: ACTION_HEADER, bg: "#FEF7E0", index: 4,
           widths: ACTION_WIDTHS, resetBody: false, notes: actionNotes_ };
}

function actionArchiveSpec_(month) {
  return { name: ACTION_ARCHIVE_PREFIX + month, header: ACTION_HEADER, bg: "#FDE293", index: 9999,
           widths: ACTION_WIDTHS, resetBody: false, notes: null };
}

function parseStep_(detail) {
  const s = str_(detail);
  const m = /^(.*?) \| (.*?) \| ข้อ (\d+): (.*) \| ทำโดย (.*) \| ตำแหน่ง: (.*)$/.exec(s);
  return m
    ? { title: m[1].trim(), topic: m[2].trim(), number: Number(m[3]), text: m[4].trim(),
        name: m[5].trim(), position: m[6].trim() }
    : { title: s, topic: "", number: "", text: "", name: "", position: "" };
}

/** Events rows with event "STEP_DONE" -> sheet "Action". Bad rows are skipped, never thrown. Returns rows written. */
function appendSteps_(ss, rows) {
  const steps = [];
  rows.forEach(function (row) {
    if (!Array.isArray(row) || row.length < 7) return;
    if (str_(row[3]).toUpperCase() !== "STEP_DONE") return;
    const ts = new Date(row[0]);
    if (isNaN(ts.getTime())) { console.error("step skipped: invalid timestamp"); return; }
    const p = parseStep_(row[6]);
    steps.push([ts, str_(row[1]), str_(row[2]), p.title, p.topic, p.number, p.text,
                p.name, p.position, num_(row[4]), num_(row[5])]);
  });
  if (steps.length === 0) return 0;

  const sheet = ensureSheet_(ss, actionSpec_(), false);
  const start = lastRow_(sheet) + 1;
  growTo_(sheet, start + steps.length - 1);
  const range = sheet.getRange(start, 1, steps.length, ACTION_HEADER.length);
  range.setNumberFormats(steps.map(function () { return actionFormats_(); }));  // "@" first: no formula injection
  range.setValues(steps);
  return steps.length;
}

/** Month rollover for Action (same rules as archiveAcks_): old months -> "Action_YYYY-MM", expired ones dropped. */
function archiveActions_(ss, tz) {
  const sh = ss.getSheetByName(ACTION_SHEET);
  if (!sh) return;
  const lastR = lastRow_(sh);
  if (lastR < 2) return;
  const n = ACTION_HEADER.length;
  const thisMonth = Utilities.formatDate(new Date(), tz, J_MONTH);
  const cutoff = KEEP_MONTHS > 0 ? shiftMonth_(thisMonth, -(KEEP_MONTHS - 1)) : "";

  const rows = sh.getRange(2, 1, lastR - 1, n).getValues();
  const keep = [];
  const byMonth = {};
  rows.forEach(function (r) {
    if (!(r[0] instanceof Date)) { if (r[0] !== "") keep.push(r); return; }
    const m = Utilities.formatDate(r[0], tz, J_MONTH);
    if (m >= thisMonth) keep.push(r);
    else if (cutoff && m < cutoff) return;                       // expired: dropped
    else (byMonth[m] = byMonth[m] || []).push(r);
  });
  if (keep.length === rows.length) return;

  Object.keys(byMonth).sort().forEach(function (m) { mergeActionArchive_(ss, m, byMonth[m]); });  // archives first
  if (keep.length) sh.getRange(2, 1, keep.length, n).setValues(keep);
  sh.getRange(2 + keep.length, 1, rows.length - keep.length, n).clearContent();
}

function mergeActionArchive_(ss, month, newRows) {
  const n = ACTION_HEADER.length;
  const sh = ensureSheet_(ss, actionArchiveSpec_(month), false);
  const last = lastRow_(sh);
  const existing = last >= 2
    ? sh.getRange(2, 1, last - 1, n).getValues().filter(function (r) { return r[0] !== ""; })
    : [];
  const time = function (r) { return r[0] instanceof Date ? r[0].getTime() : 0; };
  const seen = {};
  const merged = [];
  existing.concat(newRows).forEach(function (r) {
    const key = [time(r), r[1], r[2], r[4], r[5], r[7]].join("|");   // time, device, id, guide, step, person
    if (seen[key]) return;
    seen[key] = true;
    merged.push(r);
  });
  merged.sort(function (a, b) { return time(a) - time(b); });

  growTo_(sh, merged.length + 1);
  const range = sh.getRange(2, 1, merged.length, n);
  range.setNumberFormats(merged.map(function () { return actionFormats_(); }));
  range.setValues(merged);
  if (lastRow_(sh) - 1 !== merged.length) throw new Error("action archive row count mismatch");
}

/** Delete "Action_YYYY-MM" older than KEEP_MONTHS months (current month counts as the first). */
function pruneActionArchives_(ss, tz) {
  if (KEEP_MONTHS <= 0) return;
  const cutoff = shiftMonth_(Utilities.formatDate(new Date(), tz, J_MONTH), -(KEEP_MONTHS - 1));
  ss.getSheets().forEach(function (sh) {
    const am = ACTION_ARCHIVE_RE.exec(sh.getName());
    if (am && am[1] < cutoff) ss.deleteSheet(sh);
  });
}

/** Manual test from the editor: writes one sample row to "Action" (delete it afterwards). */
function testStepRow() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  appendSteps_(ss, [[new Date().toISOString(), "ตู้ทดสอบ", "dev-test", "STEP_DONE", 5.2, 55,
    "TEMPERATURE TOO HIGH | ข้อควรปฏิบัติ: ตู้เย็นเก็บวัคซีนเสีย | ข้อ 1: ทดสอบ | ทำโดย ทดสอบ | ตำแหน่ง: ทดสอบ"]]);
}