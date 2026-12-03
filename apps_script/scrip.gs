/**
 * Tuya T307 Monitor — pharmacy storage temperature logger
 * Sheets: Readings_YYYY-MM-DD (raw, current month) | YYYY-MM (raw archive of an old month)
 *         | Report (today's alerts) | Summary (day / week / month in one sheet)
 *         | Ack (every Telegram button press, one row each: "รับทราบเหตุการณ์", "ดำเนินการแล้ว" per guide step, and "รับทราบผลดำเนินการ", current month)
 *         | Ack_YYYY-MM (Ack archive of an old month)
 *         | Index (table of contents with links; tabs are also coloured and ordered automatically)
 * Status vocabulary (same as the Python system):
 *   Readings : OK | TEMP LOW | TEMP HIGH | HUMIDITY HIGH | OFFLINE   (combined with ", ")
 *   Report   : TEMP LOW | TEMP HIGH | HUMIDITY HIGH | OFFLINE |
 *              TEMP RECOVERED | HUMIDITY RECOVERED | ONLINE
 * Report is derived from Readings only (Readings log every state change).
 * Events batches: only "ACKNOWLEDGED" rows (Ack sheet + Report column F), "ACTION_ACKNOWLEDGED" rows
 * (Ack sheet + Report column G) and "STEP_DONE" rows (Ack sheet only) are used; other events
 * duplicate Readings and are ignored. Report and Ack use the same status words (TEMP HIGH ...).
 * Ack has two "name – position" columns (J: event acknowledger, K: action-result acknowledger).
 * Limits/intervals shown in the explanation blocks are sent by the Python system in "setup".
 *
 * Summary (rolling, current month; weeks = Monday..Sunday, clipped to the month)
 *   current week            : shown day by day (Monday .. today)
 *   week finished (Sunday passed) : its daily rows are removed and replaced by ONE weekly row
 *   4 full weeks finished   : the weekly rows are merged into ONE month-to-date row (1st .. last finished Sunday)
 *   month ends              : whole month = one row "YYYY-MM", the day sheets are merged
 *                             into the archive sheet "YYYY-MM"
 *
 * Retention
 *   Summary day / week rows : current month only (rebuilt every refresh)
 *   Summary month rows      : last KEEP_MONTHS months (including the current one)
 *   Raw data                : Readings_ day sheets stay for the current month; when a month ends they are merged
 *                             into one sheet named "YYYY-MM", which is deleted after KEEP_MONTHS months
 *   Ack                     : the sheet "Ack" holds the current month only; when a month ends its rows
 *                             move to "Ack_YYYY-MM", which is deleted after KEEP_MONTHS months
 *                             (the old sheet name "Acknowledgements" is renamed to "Ack" automatically)
 *
 * Summaries are refreshed by an hourly trigger (run installTriggers once) and, in addition, about
 * one minute after the first data of a new day arrives (so the new day shows up right after 00:00)
 * and about one minute after backlog rows of an earlier day arrive (e.g. after an outage).
 */

const READINGS_PREFIX = "Readings";
const REPORT_SHEET = "Report";
const SUMMARY_SHEET = "Summary";
const LEGACY_SUMMARY_SHEETS = ["Daily_Summary", "Weekly_Summary", "Monthly_Summary"]; // replaced by Summary

// How many months to keep (current month included). Applies to the monthly summary rows and to the
// raw "YYYY-MM" archive sheets and the "Ack_YYYY-MM" archive sheets. 0 = never delete anything.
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

const REPORT_HEADER = ["วัน-เวลา", "ชื่ออุปกรณ์", "อุณหภูมิ (°C)", "ความชื้น (%)", "สถานะ",
                       "ผู้รับทราบเหตุการณ์ (ชื่อ – ตำแหน่ง)", "ผู้รับทราบผลดำเนินการ (ชื่อ – ตำแหน่ง)"];
const REPORT_FORMATS = [TS_FORMAT, "@", "0.0", "0.0", "@", "@", "@"];
const REPORT_ACK_COL = 6;      // ผู้รับทราบเหตุการณ์ (ปุ่ม รับทราบเหตุการณ์)
const REPORT_ACT_COL = 7;      // ผู้รับทราบผลดำเนินการ (ปุ่ม รับทราบผลดำเนินการ)
const REPORT_PEOPLE_COLS = 2;  // F:G
const ACK_FONT = "#137333";

// Acknowledgements: current month in "Ack", finished months in "Ack_YYYY-MM"
const ACK_SHEET = "Ack";
const LEGACY_ACK_SHEET = "Acknowledgements";          // old name: renamed to ACK_SHEET automatically
const ACK_ARCHIVE_PREFIX = ACK_SHEET + "_";
const ACK_ARCHIVE_RE = /^Ack_(\d{4}-\d{2})$/;
// One row = one button press of one person. Column E tells which button;
// F (ข้อควรปฏิบัติ) is used by "ดำเนินการ" and "รับทราบผลดำเนินการ"; G is used by "ดำเนินการ" only.
// I (ผู้รับทราบเหตุการณ์) / J (ผู้รับทราบผลดำเนินการ) hold "ชื่อ – ตำแหน่ง" for the matching button.
const TYPE_ACK = "✅ รับทราบ";
const TYPE_STEP = "📝 ดำเนินการ";
const TYPE_ACTION_ACK = "✅ รับทราบผลดำเนินการ";
const ACK_HEADER = ["วัน-เวลา", "ชื่ออุปกรณ์", "รหัสอุปกรณ์", "เหตุการณ์", "ประเภท",
                    "ข้อควรปฏิบัติ", "ขั้นตอนที่ดำเนินการ", "อุณหภูมิ (°C)", "ความชื้น (%)",
                    "ผู้รับทราบเหตุการณ์ (ชื่อ – ตำแหน่ง)", "ผู้รับทราบผลดำเนินการ (ชื่อ – ตำแหน่ง)"];
const ACK_FORMATS = [TS_FORMAT, "@", "@", "@", "@", "@", "@", "0.0", "0.0", "@", "@"];
const ACK_WIDTHS = [150, 200, 180, 240, 120, 230, 400, 110, 100, 280, 280];
// Older Ack layouts that had the column "ผู้ดำเนินการ" (column H) are migrated automatically (migrateAckColumns_)
const OLD_ACK_PERSON_HEADER = "ผู้ดำเนินการ";
const OLD_ACK_EVENT_PERSON_HEADER = "ผู้รับทราบเหตุการณ์ (ชื่อ – ตำแหน่ง)";   // present in the 13-column layout
// Ack layout with a separate "ตำแหน่ง" column (column H): removed automatically by migrateAckDropPosition_
const OLD_ACK_POSITION_HEADER = "ตำแหน่ง";
// Layouts that were replaced (migrated automatically by migrateAckLayout_)
const OLD_ACK_COL_E = "ผู้รับทราบ";                          // old 8-column Ack: [time, device, id, event, name, position, temp, hum]
const OLD_ACTION_RE = /^Action(?:_(\d{4}-\d{2}))?$/;
const OLD_ACTION_COL_A = "วัน-เวลาที่ดำเนินการ";

// One Summary sheet: day / week / month rows share the same columns.
const T_DAY = "รายวัน";
const T_WEEK = "รายสัปดาห์";
const T_MONTH = "รายเดือน";
const TYPE_ORDER = {};
TYPE_ORDER[T_DAY] = 0;
TYPE_ORDER[T_WEEK] = 1;
TYPE_ORDER[T_MONTH] = 2;

// "Abnormal periods" column: hours of the day with TEMP HIGH / TEMP LOW / HUMIDITY HIGH / OFFLINE rows
const ABN_TYPES = ["TEMP HIGH", "TEMP LOW", "HUMIDITY HIGH", "OFFLINE"];
const ABN_HOUR_SHARE = 0.25;   // an hour counts as a period when it has >= 25% of the busiest hour's abnormal rows

const WEEK_DAYS = 7;        // a full week (Mon..Sun, entirely inside the month)
const WEEKS_PER_MONTH = 4;  // 4 full weeks finished = merged into one month-to-date row

const SUMMARY_HEADER = ["ประเภท", "ช่วงเวลา", "ชื่ออุปกรณ์", "อุณหภูมิต่ำสุด (°C)", "อุณหภูมิสูงสุด (°C)",
                        "อุณหภูมิเฉลี่ย (°C)", "ความชื้นเฉลี่ย (%)", "TEMP HIGH (ครั้ง)", "TEMP LOW (ครั้ง)",
                        "HUMIDITY HIGH (ครั้ง)", "OFFLINE (ครั้ง)", "ช่วงเวลาที่ผิดปกติบ่อย (สถานะที่พบมากสุด)"];
const SUMMARY_FORMATS = ["@", "@", "@", "0.0", "0.0", "0.0", "0.0", "0", "0", "0", "0", "@"];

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
    "• คอลัมน์ ผู้รับทราบเหตุการณ์ = ชื่อ – ตำแหน่ง (เวลา) ของคนที่กดปุ่ม รับทราบเหตุการณ์ ใน Telegram",
    "• คอลัมน์ ผู้รับทราบผลดำเนินการ = ชื่อ – ตำแหน่ง (เวลา) ของคนที่กดปุ่ม รับทราบผลดำเนินการ ใน Telegram",
    "• ประวัติถาวรของทุกปุ่ม (รวมปุ่ม ดำเนินการแล้ว ของแต่ละข้อ) อยู่ที่ชีต " + ACK_SHEET,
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

function ackNotes_() {
  return [
    "คำอธิบาย: ประวัติการกดปุ่มใน Telegram ทั้งหมดอยู่ที่ชีตนี้ (ตั้ง ACK_ENABLED=1 และ STEP_ENABLED=1 ในระบบหลัก)(Acknowledgement)",
    "• 1 แถว = การกด 1 ครั้งของ 1 คน เรียงตามเวลา อ่านจากบนลงล่างจะเห็นลำดับว่าใครทำอะไรต่อจากใคร",
    "• ประเภท  " + TYPE_ACK + " = กดปุ่ม รับทราบเหตุการณ์   |   " + TYPE_STEP + " = กดปุ่ม ดำเนินการแล้ว ของแต่ละข้อ   |   " + TYPE_ACTION_ACK + " = กดปุ่ม รับทราบผลดำเนินการ",
    "• ข้อควรปฏิบัติ ใช้กับแถว " + TYPE_STEP + " และ " + TYPE_ACTION_ACK + "  |  ขั้นตอนที่ดำเนินการ ใช้เฉพาะแถว " + TYPE_STEP + " (แถว " + TYPE_ACK + " เว้นว่างทั้งคู่)",
    "• ดูเฉพาะแบบใดแบบหนึ่ง: ใช้ตัวกรองที่คอลัมน์ ประเภท (ข้อมูล > สร้างตัวกรอง)",
    "• ไม่มีแถวซ้ำ: รับทราบซ้ำไม่บันทึกซ้ำ ข้อที่มีคนกดแล้วคนอื่นกดซ้ำไม่ได้ และรับทราบผลดำเนินการซ้ำโดยคนเดิมไม่ได้",
    "• วัน-เวลา = เวลาที่ระบบหลักบันทึก อาจช้ากว่าเวลากดจริงได้ไม่เกิน 1 รอบการอ่านเซ็นเซอร์",
    "• ชื่อ = ชื่อบัญชี Telegram | ตำแหน่ง (ต่อท้ายชื่อในคอลัมน์ ผู้รับทราบ) ตั้งด้วย ACK_POSITION (รับทราบเหตุการณ์) และ ACTION_ACK_POSITION (รับทราบผลดำเนินการ) ใน .env ถ้าไม่ได้ตั้งค่าจะแสดงเฉพาะชื่อ",
    "• แถว " + TYPE_STEP + " ไม่มีชื่อและตำแหน่งของผู้กด (มีเฉพาะข้อความขั้นตอน)",
    "• เหตุการณ์ = ใช้คำสถานะเดียวกับชีต Report (TEMP HIGH / TEMP LOW / HUMIDITY HIGH / OFFLINE ...) ตามด้วยเวลาที่เหตุการณ์เริ่ม เช่น TEMP HIGH (เริ่ม 14:41:14)",
    "• ผู้รับทราบเหตุการณ์ (ชื่อ – ตำแหน่ง) = ใช้กับแถว " + TYPE_ACK + " | ผู้รับทราบผลดำเนินการ (ชื่อ – ตำแหน่ง) = ใช้กับแถว " + TYPE_ACTION_ACK + " (แถวประเภทอื่นเว้นว่าง) รูปแบบเดียวกับชีต Report",
    "• การกดรับทราบเหตุการณ์ และรับทราบผลดำเนินการ ถูกต่อท้ายแถวเหตุการณ์ในชีต Report ของวันนี้ด้วย (คอลัมน์ ผู้รับทราบเหตุการณ์ / ผู้รับทราบผลดำเนินการ)",
    "• ชีตนี้เก็บเฉพาะเดือนปัจจุบัน เมื่อขึ้นเดือนใหม่ แถวของเดือนเก่าจะถูกย้ายไปชีต " + ACK_ARCHIVE_PREFIX + "ปี-เดือน (เช่น " + ACK_ARCHIVE_PREFIX + "2026-10)",
    "• ชีต " + ACK_ARCHIVE_PREFIX + "ปี-เดือน เก็บย้อนหลัง " + keepText_() + " เก่ากว่านั้นจะถูกลบอัตโนมัติ"
  ];
}

function summaryNotes_() {
  const L = getLimits_();
  return [
    "คำอธิบาย: รายงานสรุปอุณหภูมิ/ความชื้นของแต่ละอุปกรณ์ แบบไล่สะสม วัน → สัปดาห์ → เดือน",
    "• 1 แถว = 1 อุปกรณ์ใน 1 ช่วงเวลา เรียง รายวัน → รายสัปดาห์ → รายเดือน (ช่วงที่ใหม่กว่าอยู่บน)",
    "• รายวัน (พื้นเขียว): แสดงทีละวันเฉพาะสัปดาห์ปัจจุบัน (จันทร์ ~ วันนี้)",
    "• รายสัปดาห์ (พื้นเหลือง): สัปดาห์ จันทร์ ~ อาทิตย์ เมื่อสัปดาห์จบ (ผ่านวันอาทิตย์ไปแล้ว) แถวรายวันของสัปดาห์นั้นรวมถึงเมื่อวานจะถูกลบออกจากชีตนี้ แล้วแทนด้วย 1 แถวรายสัปดาห์",
    "   ชื่อแถว = สัปดาห์ที่ N ของเดือน ตามด้วยช่วงวันที่ในวงเล็บ (สัปดาห์ที่ 1 คือสัปดาห์ที่มีวันที่ 1 ของเดือน)",
    "   สัปดาห์ที่คาบเกี่ยวสองเดือนจะถูกตัดที่วันที่ 1 / สิ้นเดือน (นับเฉพาะวันที่อยู่ในเดือนนั้น จึงอาจมีไม่ครบ 7 วัน)",
    "• รายเดือน (พื้นฟ้า): เมื่อจบครบ " + WEEKS_PER_MONTH + " สัปดาห์เต็ม (7 วัน) แถวรายสัปดาห์จะถูกลบ แล้วรวมเป็นแถวเดือนช่วง วันที่ 1 ~ อาทิตย์สุดท้ายที่จบแล้ว",
    "   วันหลังจากนั้นแสดงเป็นรายวันต่อ และเมื่อสิ้นเดือน จะรวมทั้งเดือนเป็นแถวเดียว (เช่น 2026-11)",
    "• การลบแถวรายวัน/รายสัปดาห์ เป็นการลบเฉพาะในชีต Summary นี้ ข้อมูลดิบทุกค่ายังอยู่ในชีต Readings_ (เดือนเก่าอยู่ในชีต ปี-เดือน)",
    "• เมื่อขึ้นเดือนใหม่ ชีตรายวันของเดือนเก่าถูกรวมเป็นชีต ปี-เดือน และแถวรายเดือนเก่าเก็บย้อนหลัง " + keepText_(),
    "• ต่ำสุด/สูงสุด/เฉลี่ย ไม่รวมแถว OFFLINE ที่ไม่มีค่า",
    "• (ครั้ง) = จำนวนเหตุการณ์ นับ 1 ครั้งเมื่ออุปกรณ์เปลี่ยนจากปกติเป็นสถานะนั้น (แถวที่บันทึกซ้ำทุก " + dur_(L.log_interval) + " ระหว่างเหตุการณ์เดียวกันไม่นับซ้ำ)",
    "• เหตุการณ์ที่เกิดอยู่แล้วตอนเริ่มช่วงเวลา (เช่น ข้ามเที่ยงคืน) นับ 1 ครั้งในช่วงนั้น จึงผลรวมรายวันอาจมากกว่ารายสัปดาห์/เดือน (เหตุการณ์เดียวที่คาบเกี่ยวสองวันนับ 1 ครั้งในสัปดาห์/เดือน แต่โผล่ในรายวันของทั้งสองวัน)",
    "• สถานะผิดปกติหลายอย่างพร้อมกัน (เช่น TEMP LOW, HUMIDITY HIGH) นับแยกตามแต่ละคอลัมน์",
    "• ช่วงเวลาที่ผิดปกติบ่อย = ช่วงชั่วโมงของวัน (ตาม timezone ของ Spreadsheet) ที่พบแถวผิดปกติ (TEMP HIGH / TEMP LOW / HUMIDITY HIGH / OFFLINE) มาก",
    "   นับชั่วโมงที่มีแถวผิดปกติอย่างน้อย " + Math.round(ABN_HOUR_SHARE * 100) + "% ของชั่วโมงที่มากที่สุด ชั่วโมงที่ติดกันรวมเป็น 1 ช่วง",
    "   แสดงทุกช่วง ช่วงละ 1 บรรทัด เรียงตามเวลา ท้ายบรรทัดคือสถานะที่พบมากที่สุดในช่วงนั้น (ไม่มีการตัดช่วงทิ้ง)",
    "• ข้อมูลที่ส่งเข้ามาย้อนหลัง (หลังระบบหลักดับแล้วกลับมา) จะถูกคำนวณใหม่ภายในประมาณ 1 นาทีหลังได้รับ",
    "• อัปเดตทุกชั่วโมงโดยตัวตั้งเวลา (ต้องรัน installTriggers หนึ่งครั้ง) และอัปเดตอีกครั้งประมาณ 1 นาทีหลังได้ข้อมูลแรกของวันใหม่",
    "• ข้อมูลของวันปัจจุบันเป็นข้อมูลถึงการอัปเดตล่าสุดเท่านั้น อาจช้าได้ถึง 1 ชั่วโมง",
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
  else if (req.sheet === "Events") written = appendAcks_(ss, req.rows); // ACKNOWLEDGED + STEP_DONE + ACTION_ACKNOWLEDGED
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

  // First data of a new day, or backlog rows of an earlier day (after an outage): refresh the summaries
  // shortly (separate one-shot trigger, so this request stays fast).
  try {
    ensureDailyRun_(tz);
    const todayName = readingsName_(new Date(), tz);
    if (Object.keys(byDay).some(function (n) { return n !== todayName; })) scheduleSummaryRun_();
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
 * Columns 6 (event acknowledgers) and 7 (action-result acknowledgers) are carried over from the
 * existing rows; new rows start with "".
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
      fresh.push([it[0], name, it[2], it[3], text, "", ""]);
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
  body.setFontColors(vals.map(function (r) {
    const c = colorOf_(r[4]);
    return [c, c, c, c, c, ACK_FONT, ACK_FONT];
  }));
  body.setBackgrounds(all.map(function (x) {
    const bg = x.isNew ? NEW_ROW_BG : "#FFFFFF";
    return REPORT_FORMATS.map(function () { return bg; });
  }));
  try {  // cosmetic: names of acknowledgers are listed one per line
    body.setVerticalAlignment("top");
    sheet.getRange(2, REPORT_ACK_COL, vals.length, REPORT_PEOPLE_COLS).setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP);
    sheet.autoResizeRows(2, vals.length);
  } catch (err) {
    console.error("Report formatting failed: " + err);
  }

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

// ── Ack ("รับทราบเหตุการณ์" pressed in Telegram) ────────────────────────────

/** Old name "Acknowledgements" -> "Ack" (data and formatting are kept, nothing is copied). */
function migrateAckSheetName_(ss) {
  const legacy = ss.getSheetByName(LEGACY_ACK_SHEET);
  if (legacy && !ss.getSheetByName(ACK_SHEET)) legacy.setName(ACK_SHEET);
}

/** Events row: [ts, location, device_id, event, temp, hum, detail]. Events "ACKNOWLEDGED",
 *  "STEP_DONE" and "ACTION_ACKNOWLEDGED" each become ONE row in the Ack sheet (column E tells which);
 *  other events are ignored. ACKNOWLEDGED and ACTION_ACKNOWLEDGED are also added to the Report sheet
 *  (column F and column G respectively). In Ack, the person is stored in columns J / K
 *  ("name – position") for the ACKNOWLEDGED / ACTION_ACKNOWLEDGED rows; STEP_DONE rows have no name column.
 *  ACKNOWLEDGED detail        = "<title> | รับทราบโดย <n> | ตำแหน่ง: <position>"
 *  STEP_DONE detail           = "<title> | <guide title> | ข้อ <n>: <step text> | ทำโดย <name> | ตำแหน่ง: <position>"
 *  ACTION_ACKNOWLEDGED detail = "<title> | <guide title> | รับทราบผลดำเนินการโดย <name> | ตำแหน่ง: <position>"
 *  Bad rows are skipped, never thrown: a throw would make the client retry the same Events batch forever. */
function appendAcks_(ss, rows) {
  migrateAckLayout_(ss);   // old 8-column Ack / separate Action sheets -> this layout (no-op once done)
  const out = [];
  const acks = [];         // ACKNOWLEDGED + ACTION_ACKNOWLEDGED: also listed in the Report sheet
  rows.forEach(function (row) {
    if (!Array.isArray(row) || row.length < 7) return;
    const kind = str_(row[3]).toUpperCase();
    if (kind !== "ACKNOWLEDGED" && kind !== "STEP_DONE" && kind !== "ACTION_ACKNOWLEDGED") return;
    const ts = new Date(row[0]);
    if (isNaN(ts.getTime())) { console.error(kind + " skipped: invalid timestamp"); return; }
    const device = str_(row[1]), deviceId = str_(row[2]), temp = num_(row[4]), hum = num_(row[5]);
    if (kind === "ACKNOWLEDGED") {
      const p = parseAck_(row[6]);
      acks.push({ ts: ts, device: device, deviceId: deviceId, title: p.title,
                  name: p.name, position: p.position, temp: temp, hum: hum, col: REPORT_ACK_COL });
      out.push([ts, device, deviceId, eventLabel_(p.title), TYPE_ACK, "", "", temp, hum,
                personText_(p.name, p.position), ""]);
    } else if (kind === "STEP_DONE") {
      const p = parseStep_(row[6]);
      out.push([ts, device, deviceId, eventLabel_(p.title), TYPE_STEP, p.topic, stepText_(p.number, p.text),
                temp, hum, "", ""]);
    } else {
      const p = parseActionAck_(row[6]);
      acks.push({ ts: ts, device: device, deviceId: deviceId, title: p.title,
                  name: p.name, position: p.position, temp: temp, hum: hum, col: REPORT_ACT_COL });
      out.push([ts, device, deviceId, eventLabel_(p.title), TYPE_ACTION_ACK, p.topic, "",
                temp, hum, "", personText_(p.name, p.position)]);
    }
  });
  if (out.length === 0) return 0;
  out.sort(function (a, b) { return a[0] - b[0]; });

  const sheet = ensureSheet_(ss, ackSpec_(), false);
  const start = lastRow_(sheet) + 1;
  growTo_(sheet, start + out.length - 1);
  const range = sheet.getRange(start, 1, out.length, ACK_HEADER.length);
  range.setNumberFormats(out.map(function () { return ACK_FORMATS; }));  // "@" first: no formula injection
  range.setValues(out);

  // The history is stored. A Report failure must NOT fail the batch (the retry would duplicate rows).
  if (acks.length) {
    try {
      attachAcksToReport_(ss, acks);
    } catch (err) {
      console.error("Report ack update failed: " + err);
    }
  }
  return out.length;
}

function parseAck_(detail) {
  // Prefer right-anchored markers so a rare "|" inside a name does not shift fields.
  const s = str_(detail);
  const pos = s.lastIndexOf(" | ตำแหน่ง: ");
  if (pos < 0) return { title: s, name: "", position: "" };
  const position = s.slice(pos + " | ตำแหน่ง: ".length).trim();
  const head = s.slice(0, pos);
  const mid = head.lastIndexOf(" | รับทราบโดย ");
  if (mid < 0) return { title: s, name: "", position: position };
  return {
    title: head.slice(0, mid).trim(),
    name: head.slice(mid + " | รับทราบโดย ".length).trim(),
    position: position
  };
}

function parseStep_(detail) {
  // Right-anchored: ตำแหน่ง, ทำโดย, ข้อ N: — tolerates "|" inside free text.
  const s = str_(detail);
  const pos = s.lastIndexOf(" | ตำแหน่ง: ");
  if (pos < 0) return { title: s, topic: "", number: "", text: "", name: "", position: "" };
  const position = s.slice(pos + " | ตำแหน่ง: ".length).trim();
  const head = s.slice(0, pos);
  const by = head.lastIndexOf(" | ทำโดย ");
  if (by < 0) return { title: s, topic: "", number: "", text: "", name: "", position: position };
  const name = head.slice(by + " | ทำโดย ".length).trim();
  const left = head.slice(0, by);
  const step = left.match(/ \| ข้อ (\d+): (.*)$/);
  if (!step) return { title: left.trim(), topic: "", number: "", text: "", name: name, position: position };
  const before = left.slice(0, step.index);
  const number = Number(step[1]);
  const stepText = step[2].trim();
  const sep = before.indexOf(" | ");
  if (sep < 0) {
    return { title: before.trim(), topic: "", number: number, text: stepText, name: name, position: position };
  }
  return {
    title: before.slice(0, sep).trim(),
    topic: before.slice(sep + 3).trim(),
    number: number,
    text: stepText,
    name: name,
    position: position
  };
}

/** ACTION_ACKNOWLEDGED detail = "<title> | <guide title> | รับทราบผลดำเนินการโดย <name> | ตำแหน่ง: <position>" */
function parseActionAck_(detail) {
  const s = str_(detail);
  const pos = s.lastIndexOf(" | ตำแหน่ง: ");
  if (pos < 0) return { title: s, topic: "", name: "", position: "" };
  const position = s.slice(pos + " | ตำแหน่ง: ".length).trim();
  const head = s.slice(0, pos);
  const mid = head.lastIndexOf(" | รับทราบผลดำเนินการโดย ");
  if (mid < 0) return { title: s, topic: "", name: "", position: position };
  const left = head.slice(0, mid);
  const name = head.slice(mid + " | รับทราบผลดำเนินการโดย ".length).trim();
  const sep = left.indexOf(" | ");
  if (sep < 0) return { title: left.trim(), topic: "", name: name, position: position };
  return {
    title: left.slice(0, sep).trim(),
    topic: left.slice(sep + 3).trim(),
    name: name,
    position: position
  };
}

/** "name – position" (same wording as the Report columns, without the time). */
function personText_(name, position) {
  const n = str_(name) || "ไม่ทราบชื่อ";
  const p = str_(position);
  return p ? n + " – " + p : n;
}

function stepText_(number, text) { return number === "" ? text : "ข้อ " + number + ": " + text; }

/**
 * Alarm title from Telegram -> same wording as the Report sheet.
 *   "TEMPERATURE TOO HIGH (started 14:41:14)" -> "TEMP HIGH (เริ่ม 14:41:14)"
 * Unknown titles are kept as they are.
 */
function eventLabel_(title) {
  const s = str_(title);
  const st = canon_(s);
  if (ABN_TYPES.indexOf(st) < 0 && st !== "TEMP RECOVERED" && st !== "HUMIDITY RECOVERED" && st !== "ONLINE") return s;
  const m = /\(\s*started\s+([^)]+?)\s*\)/i.exec(s);
  return m ? st + " (เริ่ม " + m[1] + ")" : st;
}

/** Manual test from the editor: writes one sample "ดำเนินการ" row to Ack (delete it afterwards). */
function testStepRow() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  appendAcks_(ss, [[new Date().toISOString(), "ตู้ทดสอบ", "dev-test", "STEP_DONE", 5.2, 55,
    "TEMPERATURE TOO HIGH | ข้อควรปฏิบัติ: ตู้เย็นเก็บวัคซีนเสีย | ข้อ 1: ทดสอบ | ทำโดย ทดสอบ | ตำแหน่ง: ทดสอบ"]]);
}

/** Add "name – position (HH:mm)" to the newest matching abnormal Report row of that device,
 *  in column F (REPORT_ACK_COL) or G (REPORT_ACT_COL). */
function attachAcksToReport_(ss, acks) {
  const sheet = ss.getSheetByName(REPORT_SHEET);
  if (!sheet) return;
  const lastR = lastRow_(sheet);
  if (lastR < 2) return;
  const tz = ss.getSpreadsheetTimeZone();
  const vals = sheet.getRange(2, 1, lastR - 1, REPORT_HEADER.length).getValues();
  let changed = false;

  acks.forEach(function (a) {
    const want = canon_(a.title);
    let best = -1;
    vals.forEach(function (r, i) {
      if (!(r[0] instanceof Date) || str_(r[1]) !== a.device || r[0].getTime() > a.ts.getTime()) return;
      const st = canon_(r[4]);
      if (ABN_TYPES.indexOf(st) < 0) return;                           // only abnormal rows
      if (ABN_TYPES.indexOf(want) >= 0 && st !== want) return;         // same kind as the acknowledged alarm
      if (best < 0 || r[0].getTime() >= vals[best][0].getTime()) best = i;
    });
    if (best < 0) return;   // e.g. alarm started yesterday: Report was cleared, history is in the Ack sheet

    const idx = a.col - 1;
    const line = (a.name || "ไม่ทราบชื่อ") + (a.position ? " – " + a.position : "") +
                 " (" + Utilities.formatDate(a.ts, tz, "HH:mm") + ")";
    const cur = str_(vals[best][idx]);
    if (cur.split("\n").indexOf(line) >= 0) return;
    vals[best][idx] = cur ? cur + "\n" + line : line;
    changed = true;
  });
  if (!changed) return;

  const cols = sheet.getRange(2, REPORT_ACK_COL, vals.length, REPORT_PEOPLE_COLS);   // F:G
  cols.setNumberFormat("@");
  cols.setValues(vals.map(function (r) {
    return [r[REPORT_ACK_COL - 1], r[REPORT_ACT_COL - 1]];
  }));
  try {
    cols.setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP).setFontColor(ACK_FONT).setVerticalAlignment("top");
    sheet.autoResizeRows(2, vals.length);
  } catch (err) {
    console.error("ack formatting failed: " + err);
  }
}

/**
 * Month rollover for Ack: rows of finished months move from "Ack" to "Ack_YYYY-MM"
 * (created if missing, merged if it already exists, e.g. a late acknowledgement after the month ended).
 * Rows older than KEEP_MONTHS months are dropped instead of archived.
 * Order: archive sheets are written first, then "Ack" is rewritten, so nothing is lost if a step fails
 * (a retry merges the same rows again; duplicates are removed when merging).
 */
function archiveAcks_(ss, tz) {
  const sh = ss.getSheetByName(ACK_SHEET);
  if (!sh) return;
  const lastR = lastRow_(sh);
  if (lastR < 2) return;
  const n = ACK_HEADER.length;
  const thisMonth = Utilities.formatDate(new Date(), tz, J_MONTH);
  const cutoff = KEEP_MONTHS > 0 ? shiftMonth_(thisMonth, -(KEEP_MONTHS - 1)) : "";

  const rows = sh.getRange(2, 1, lastR - 1, n).getValues();
  const keep = [];
  const byMonth = {};
  rows.forEach(function (r) {
    if (!(r[0] instanceof Date)) { if (r[0] !== "") keep.push(r); return; }   // unknown row: leave it alone
    const m = Utilities.formatDate(r[0], tz, J_MONTH);
    if (m >= thisMonth) keep.push(r);
    else if (cutoff && m < cutoff) return;                                    // expired: dropped
    else (byMonth[m] = byMonth[m] || []).push(r);
  });
  if (keep.length === rows.length) return;                                    // nothing to move

  Object.keys(byMonth).sort().forEach(function (m) { mergeAckArchive_(ss, m, byMonth[m]); });

  // Rewrite "Ack": write the kept rows over the top first, then clear the leftover tail.
  if (keep.length) sh.getRange(2, 1, keep.length, n).setValues(keep);
  sh.getRange(2 + keep.length, 1, rows.length - keep.length, n).clearContent();
}

/** Add rows to the sheet "Ack_YYYY-MM" (existing rows kept, duplicates removed, sorted by time). */
function mergeAckArchive_(ss, month, newRows) {
  mergeAckSheet_(ss, ackArchiveSpec_(month), newRows);
}

function mergeAckSheet_(ss, spec, newRows) {
  const n = ACK_HEADER.length;
  const sh = ensureSheet_(ss, spec, false);
  const last = lastRow_(sh);
  const existing = last >= 2
    ? sh.getRange(2, 1, last - 1, n).getValues().filter(function (r) { return r[0] !== ""; })
    : [];

  const time = function (r) { return r[0] instanceof Date ? r[0].getTime() : 0; };
  const seen = {};
  const merged = [];
  existing.concat(newRows).forEach(function (r) {
    const key = [time(r), r[1], r[2], r[3], r[4], r[5], r[6], r[9], r[10]].join("|");   // time, device, id, alarm, type, guide, step, who(ack), who(action)
    if (seen[key]) return;
    seen[key] = true;
    merged.push(r);
  });
  merged.sort(function (a, b) { return time(a) - time(b); });

  growTo_(sh, merged.length + 1);
  const range = sh.getRange(2, 1, merged.length, n);
  range.setNumberFormats(merged.map(function () { return ACK_FORMATS; }));
  range.setValues(merged);
  if (merged.length < existing.length) {
    sh.getRange(2 + merged.length, 1, existing.length - merged.length, n).clearContent();   // duplicates removed: clear the tail
  }
  if (lastRow_(sh) - 1 !== merged.length) throw new Error("ack archive row count mismatch");
}

/**
 * One-time layout migration (safe to run again; does nothing when everything is migrated):
 *   1) "Ack" and "Ack_YYYY-MM" in the old 8-column layout (…, ผู้รับทราบ, ตำแหน่ง, temp, hum) -> 11 columns
 *      (every old row is an acknowledgement: ประเภท = TYPE_ACK).
 *   2) the separate "Action" / "Action_YYYY-MM" sheets -> their rows are merged into Ack / Ack_YYYY-MM, then the sheets are deleted.
 */
function migrateAckLayout_(ss) {
  const names = ss.getSheets().map(function (s) { return s.getName(); });
  names.forEach(function (name) {
    if (name !== ACK_SHEET && !ACK_ARCHIVE_RE.test(name)) return;
    const sh = ss.getSheetByName(name);
    if (sh.getRange(1, 5).getValue() !== OLD_ACK_COL_E) return;     // already migrated
    const am = ACK_ARCHIVE_RE.exec(name);
    migrateOldAckSheet_(ss, sh, am ? ackArchiveSpec_(am[1]) : ackSpec_());
  });

  migrateAckColumns_(ss);     // older Ack layouts with the column "ผู้ดำเนินการ" -> 12 columns (with ตำแหน่ง)
  migrateAckDropPosition_(ss); // layout with ตำแหน่ง (column H) -> 11 columns

  const tz = ss.getSpreadsheetTimeZone();
  const thisMonth = Utilities.formatDate(new Date(), tz, J_MONTH);
  names.forEach(function (name) {
    if (!OLD_ACTION_RE.test(name)) return;
    const sh = ss.getSheetByName(name);
    if (!sh || sh.getRange(1, 1).getValue() !== OLD_ACTION_COL_A) return;
    const last = lastRow_(sh);
    const byMonth = {};
    if (last >= 2) {
      // old: [time, device, id, alarm, guide, step no., step text, name, position, temp, hum]
      sh.getRange(2, 1, last - 1, 11).getValues().forEach(function (r) {
        if (!(r[0] instanceof Date)) return;
        const m = Utilities.formatDate(r[0], tz, J_MONTH);
        (byMonth[m] = byMonth[m] || []).push(
          [r[0], r[1], r[2], r[3], TYPE_STEP, r[4], stepText_(r[5], r[6]), r[9], r[10], "", ""]);
      });
    }
    Object.keys(byMonth).sort().forEach(function (m) {
      mergeAckSheet_(ss, m === thisMonth ? ackSpec_() : ackArchiveSpec_(m), byMonth[m]);
    });
    ss.deleteSheet(sh);                                             // only after every merge succeeded
  });
}

/**
 * "Ack" and "Ack_YYYY-MM" that still have the column "ผู้ดำเนินการ" (column H; 11-column layout, or the
 * 13-column layout with the two "ชื่อ – ตำแหน่ง" columns) -> 12-column layout (with ตำแหน่ง, later removed by
 * migrateAckDropPosition_): time, device, id, event, type, guide, step, position, temp, hum, who acknowledged event, who acknowledged action.
 * The "ผู้ดำเนินการ" name is dropped; for 11-column sheets K / L are filled from it first (name – position).
 * The old explanation block (right of the table) is cleared; ensureSheet_ rewrites it. No-op once migrated.
 */
function migrateAckColumns_(ss) {
  const n = ACK_HEADER.length;
  ss.getSheets().forEach(function (sh) {
    const name = sh.getName();
    const am = ACK_ARCHIVE_RE.exec(name);
    if (name !== ACK_SHEET && !am) return;
    if (sh.getRange(1, 5).getValue() !== ACK_HEADER[4]) return;                      // not an "ประเภท" layout (old 8-column: handled before)
    if (sh.getRange(1, 8).getValue() !== OLD_ACK_PERSON_HEADER) return;              // already migrated
    const wide = sh.getRange(1, 12).getValue() === OLD_ACK_EVENT_PERSON_HEADER;      // 13-column layout?
    const oldCols = wide ? 13 : 11;

    const last = lastRow_(sh);
    const old = last >= 2 ? sh.getRange(2, 1, last - 1, oldCols).getValues() : [];
    const rows = old.map(function (r) {
      const who = personText_(r[7], r[8]);
      const evt = wide ? r[11] : (r[4] === TYPE_ACK ? who : "");
      const act = wide ? r[12] : (r[4] === TYPE_ACTION_ACK ? who : "");
      return [r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[8], r[9], r[10], evt, act];
    });

    const maxC = sh.getMaxColumns();
    if (maxC >= n) sh.getRange(1, n, sh.getMaxRows(), maxC - n + 1).clear();         // old notes block / leftover columns
    if (sh.getMaxColumns() < n) sh.insertColumnsAfter(sh.getMaxColumns(), n - sh.getMaxColumns());
    if (rows.length) {
      const rng = sh.getRange(2, 1, rows.length, n);
      rng.setNumberFormats(rows.map(function () { return ACK_FORMATS; }));
      rng.setValues(rows);
    }
    ensureSheet_(ss, am ? ackArchiveSpec_(am[1]) : ackSpec_(), true);               // new header, widths, explanation block
  });
}

/** Ack / Ack_YYYY-MM with the column "ตำแหน่ง" (column H) -> that column is deleted (data of the other columns moves left). */
function migrateAckDropPosition_(ss) {
  ss.getSheets().forEach(function (sh) {
    const name = sh.getName();
    const am = ACK_ARCHIVE_RE.exec(name);
    if (name !== ACK_SHEET && !am) return;
    if (sh.getRange(1, 8).getValue() !== OLD_ACK_POSITION_HEADER) return;   // already migrated
    sh.deleteColumn(8);
    ACK_WIDTHS.forEach(function (w, i) { sh.setColumnWidth(i + 1, w); });
    ensureSheet_(ss, am ? ackArchiveSpec_(am[1]) : ackSpec_(), true);       // explanation block moved left: rewrite it
  });
}

function migrateOldAckSheet_(ss, sh, spec) {
  const n = ACK_HEADER.length;
  const last = lastRow_(sh);
  const rows = last >= 2
    ? sh.getRange(2, 1, last - 1, 8).getValues()
        .filter(function (r) { return r.some(function (v) { return v !== ""; }); })
        .map(function (r) { return [r[0], r[1], r[2], r[3], TYPE_ACK, "", "", r[6], r[7], personText_(r[4], r[5]), ""]; })
    : [];

  // The old explanation block sat right of the old table (columns J..): it would now cover the new columns.
  const maxC = sh.getMaxColumns();
  if (maxC > 8) sh.getRange(1, 9, sh.getMaxRows(), maxC - 8).clear();
  if (sh.getMaxColumns() < n) sh.insertColumnsAfter(sh.getMaxColumns(), n - sh.getMaxColumns());

  if (rows.length) {
    const range = sh.getRange(2, 1, rows.length, n);
    range.setNumberFormats(rows.map(function () { return ACK_FORMATS; }));
    range.setValues(rows);
  }
  if (last - 1 > rows.length) sh.getRange(2 + rows.length, 1, last - 1 - rows.length, n).clearContent();
  ensureSheet_(ss, spec, true);   // header differs now: rewrites header + widths + explanation block
}

// ── Summary (rolling: day -> week -> month, in one sheet) ───────────────────

/** Manual: whole month (month = "YYYY-MM"; default = current month). Normally written automatically at month end. */
function generateMonthlySummary(date) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tz = ss.getSpreadsheetTimeZone();
  const d = date instanceof Date ? date : new Date();
  monthlySummaryFor_(ss, Utilities.formatDate(d, tz, J_MONTH));
}

/** Whole month = day sheets of that month + the archive sheet "YYYY-MM" (if the month was already merged). */
function monthlySummaryFor_(ss, month) {
  const tz = ss.getSpreadsheetTimeZone();
  const prefix = READINGS_PREFIX + "_" + month + "-";
  const names = ss.getSheets().map(function (s) { return s.getName(); })
    .filter(function (n) { return n === month || n.indexOf(prefix) === 0; });
  upsertSummary_(ss, T_MONTH, month, toRows_(T_MONTH, month, aggregate_(ss, tz, names)));
}

/**
 * Rows to show for the CURRENT month. Weeks are Monday..Sunday, clipped to the month; a week is finished
 * once its Sunday is before today.
 *   finished weeks, fewer than 4 full ones : one row per finished week
 *   4 full weeks finished                  : ONE month-to-date row (day 1 .. last finished Sunday)
 *   then one row per day from the first day not covered above up to today
 * The final whole-month row ("YYYY-MM") is written when the month ends.
 */
function summaryRows_(ss, tz, now) {
  const month = Utilities.formatDate(now, tz, J_MONTH);
  const today = Number(Utilities.formatDate(now, tz, "d"));
  const year = Number(month.slice(0, 4)), mon = Number(month.slice(5, 7));
  const isSunday = function (d) { return new Date(Date.UTC(year, mon - 1, d)).getUTCDay() === 0; };
  const out = [];

  const add = function (type, label, from, to) {
    const names = [];
    for (let d = from; d <= to; d++) names.push(dayName_(month, d));
    out.push.apply(out, toRows_(type, label, aggregate_(ss, tz, names)));
  };
  const dayLabel = function (d) { return month + "-" + pad2_(d); };

  const weeks = [];            // finished weeks: [fromDay, toDay]
  let from = 1;
  for (let d = 1; d < today; d++) {
    if (isSunday(d)) { weeks.push([from, d]); from = d + 1; }
  }
  const fullWeeks = weeks.filter(function (w) { return w[1] - w[0] + 1 === WEEK_DAYS; }).length;

  if (fullWeeks >= WEEKS_PER_MONTH) {
    add(T_MONTH, dayLabel(1) + " ~ " + dayLabel(weeks[weeks.length - 1][1]), 1, weeks[weeks.length - 1][1]);
  } else {
    weeks.forEach(function (w, i) {
      add(T_WEEK, "สัปดาห์ที่ " + (i + 1) + " (" + dayLabel(w[0]) + " ~ " + dayLabel(w[1]) + ")", w[0], w[1]);
    });
  }
  for (let d = from; d <= today; d++) add(T_DAY, dayLabel(d), d, d);
  return out;
}

/** Replace every day / week / month-to-date row with `rows`; finished-month rows ("YYYY-MM") are kept. */
function replaceCurrentMonth_(ss, tz, rows) {
  const sh = ensureSheet_(ss, summarySpec_(), false);
  const n = SUMMARY_HEADER.length;
  const lastR = lastRow_(sh);
  const month = Utilities.formatDate(new Date(), tz, J_MONTH);

  let all = lastR >= 2
    ? sh.getRange(2, 1, lastR - 1, n).getValues().filter(function (r) { return r[0] !== ""; })
    : [];
  all = all.filter(function (r) {
    const label = String(r[1]);
    return r[0] === T_MONTH && label.indexOf("~") < 0 && label !== month;
  });
  all = pruneSummary_(all.concat(rows), tz);
  sortSummary_(all);
  writeSummary_(sh, all, lastR);
}

/** Hourly trigger target (and one-shot after the first data of a new day / after backlog rows). */
function runSummaries() {
  withLock_(refreshAllSummaries_);
}

function refreshAllSummaries_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tz = ss.getSpreadsheetTimeZone();
  clearReportIfNewDay_(ss);
  const now = new Date();
  // Month that just ended: write its final whole-month row first (so the day / week rows of that month
  // are never dropped without a replacement, even if merging the day sheets fails below).
  monthlySummaryFor_(ss, shiftMonth_(Utilities.formatDate(now, tz, J_MONTH), -1));
  replaceCurrentMonth_(ss, tz, summaryRows_(ss, tz, now));
  maintainRetention_(ss, tz);
}

/** Merge finished months into "YYYY-MM" / "Ack_YYYY-MM", delete expired archives, drop out-of-date Summary rows. */
function maintainRetention_(ss, tz) {
  archiveOldMonths_(ss, tz);
  migrateAckSheetName_(ss);
  migrateAckLayout_(ss);
  try {
    archiveAcks_(ss, tz);                    // a failure here must not block the other steps
  } catch (err) {
    console.error("Ack archive failed (rows kept in " + ACK_SHEET + "): " + err);
  }
  pruneArchives_(ss, tz);
  upsertSummary_(ss, null, null, []);        // retention applies even when no new data came in
  try {
    organizeSheets_(ss);                     // Index sheet, tab colours, tab order (cosmetic)
  } catch (err) {
    console.error("organizeSheets failed: " + err);
  }
}

/** Manual: rebuild the Summary from every existing Readings_ / YYYY-MM sheet. Run once after updating this script. */
function rebuildAllSummaries() {
  withLock_(function () {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const tz = ss.getSpreadsheetTimeZone();
    const thisMonth = Utilities.formatDate(new Date(), tz, J_MONTH);

    const months = {};
    ss.getSheets().forEach(function (s) {
      const name = s.getName();
      const m = /^Readings_(\d{4}-\d{2})-\d{2}$/.exec(name);
      if (m) months[m[1]] = true;
      else if (/^\d{4}-\d{2}$/.test(name)) months[name] = true;
    });
    Object.keys(months).sort().forEach(function (m) {
      if (m < thisMonth) monthlySummaryFor_(ss, m);   // finished months
    });

    replaceCurrentMonth_(ss, tz, summaryRows_(ss, tz, new Date()));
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
 * hours[h] = [TEMP HIGH, TEMP LOW, HUMIDITY HIGH, OFFLINE] row counts of hour h (for the "abnormal periods" column).
 */
function aggregate_(ss, tz, sheetNames) {
  const stats = {};
  const prev = {}; // device -> state of its previous row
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
        min: Infinity, max: -Infinity, tSum: 0, tN: 0, hSum: 0, hN: 0, high: 0, low: 0, hum: 0, off: 0,
        hours: hours24_()
      });
      const p = prev[name] || (prev[name] = { high: false, low: false, hum: false, off: false });
      const ts = time(r);
      const t = num_(r[3]), h = num_(r[4]);
      if (t !== "") { s.min = Math.min(s.min, t); s.max = Math.max(s.max, t); s.tSum += t; s.tN++; }
      if (h !== "") { s.hSum += h; s.hN++; }
      const f = flagsOf_(r[5]);
      if (f.indexOf("OFFLINE") >= 0) {
        if (!p.off) s.off++;
        p.off = true;            // temperature / humidity state is unknown while offline: keep it
        if (ts) s.hours[hourOf_(ts, tz)][3]++;
      } else {
        p.off = false;
        const high = f.indexOf("TEMP HIGH") >= 0;
        const low = f.indexOf("TEMP LOW") >= 0;
        const hum = f.indexOf("HUMIDITY HIGH") >= 0;
        if (high && !p.high) s.high++;
        if (low && !p.low) s.low++;
        if (hum && !p.hum) s.hum++;
        p.high = high; p.low = low; p.hum = hum;

        if (ts && (high || low || hum)) {
          const hh = s.hours[hourOf_(ts, tz)];
          if (high) hh[0]++;
          if (low) hh[1]++;
          if (hum) hh[2]++;
        }
      }
    });
  });
  return stats;
}

function hours24_() {
  const a = [];
  for (let i = 0; i < 24; i++) a.push([0, 0, 0, 0]);
  return a;
}

function hourOf_(ts, tz) { return Number(Utilities.formatDate(new Date(ts), tz, "H")); }

/**
 * Busy hours (>= ABN_HOUR_SHARE of the busiest hour) merged into periods, each with the abnormality
 * that occurs most in it. ALL periods are listed, one per line, in time order:
 *   "00:00-02:59 TEMP HIGH\n13:00-14:59 TEMP HIGH\n22:00-22:59 TEMP LOW"
 * "" when nothing abnormal.
 */
function abnormalPeriods_(hours) {
  const tot = hours.map(function (h) { return h[0] + h[1] + h[2] + h[3]; });
  const max = Math.max.apply(null, tot);
  if (max <= 0) return "";
  const thr = Math.max(1, Math.ceil(max * ABN_HOUR_SHARE));
  const lines = [];
  let h = 0;
  while (h < 24) {
    if (tot[h] < thr) { h++; continue; }
    let e = h;
    while (e + 1 < 24 && tot[e + 1] >= thr) e++;
    const cnt = [0, 0, 0, 0];
    for (let k = h; k <= e; k++) for (let t = 0; t < 4; t++) cnt[t] += hours[k][t];
    let best = 0;
    for (let t = 1; t < 4; t++) if (cnt[t] > cnt[best]) best = t;
    lines.push(pad2_(h) + ":00-" + pad2_(e) + ":59 " + ABN_TYPES[best]);
    h = e + 1;
  }
  return lines.join("\n");
}

function toRows_(type, label, stats) {
  return Object.keys(stats).sort().map(function (name) {
    const s = stats[name];
    return [type, label, name,
      s.tN ? s.min : "", s.tN ? s.max : "",
      s.tN ? s.tSum / s.tN : "", s.hN ? s.hSum / s.hN : "",
      s.high, s.low, s.hum, s.off, abnormalPeriods_(s.hours)];
  });
}

// ── Summary sheet: upsert + retention + colours ─────────────────────────────

/**
 * Replace the rows of (type, key) with `rows` (when given), then apply the retention rules
 * and rewrite the whole sheet (it is small: this month's rows + KEEP_MONTHS months).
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

/** First date inside a period label: "สัปดาห์ที่ 4 (2026-11-16 ~ 2026-11-22)" -> "2026-11-16"; "2026-11" -> "2026-11". */
function keyOf_(label) {
  const m = /\d{4}-\d{2}(-\d{2})?/.exec(String(label));
  return m ? m[0] : String(label);
}

/** day / week rows = current month only | month rows = last KEEP_MONTHS months (finished months + the month-to-date row). */
function pruneSummary_(rows, tz) {
  const month = Utilities.formatDate(new Date(), tz, J_MONTH);
  const cutoff = KEEP_MONTHS > 0 ? shiftMonth_(month, -(KEEP_MONTHS - 1)) : "";
  return rows.filter(function (r) {
    const label = String(r[1]);
    if (r[0] === T_DAY || r[0] === T_WEEK) return keyOf_(label).slice(0, 7) === month;
    if (r[0] === T_MONTH) return !cutoff || label >= cutoff;
    return false;
  });
}

function sortSummary_(rows) {
  rows.sort(function (a, b) {
    const t = TYPE_ORDER[a[0]] - TYPE_ORDER[b[0]];
    if (t) return t;
    const la = keyOf_(a[1]), lb = keyOf_(b[1]);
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
  if (rows.length > 0) {
    const range = sh.getRange(2, 1, rows.length, n);
    range.setNumberFormats(rows.map(function () { return SUMMARY_FORMATS; }));
    range.setValues(rows);
    range.setBackgrounds(rows.map(function (r) {
      const bg = summaryBg_(r);
      return SUMMARY_FORMATS.map(function () { return bg; });
    }));
    range.setVerticalAlignment("top");
    sh.getRange(2, 1, rows.length, 1).setFontWeight("bold");
    sh.getRange(2, n, rows.length, 1).setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP);  // one period per line
  }
  // Cosmetic only: fit row heights to the multi-line cells (also shrinks rows left over from before)
  try {
    if (clearTo >= 2) sh.autoResizeRows(2, clearTo - 1);
  } catch (err) {
    console.error("autoResizeRows failed: " + err);
  }
}

/** Day = green. Week = A/B alternating per week. Month = A/B alternating per month. */
function summaryBg_(row) {
  const label = String(row[1]);
  if (row[0] === T_DAY) return DAY_BG;
  if (row[0] === T_WEEK) return weekIndex_(keyOf_(label)) % 2 ? YELLOW_B : YELLOW_A;
  const monthNo = Number(label.slice(0, 4)) * 12 + Number(label.slice(5, 7));
  return monthNo % 2 ? MONTH_BG_B : MONTH_BG_A;
}

/** 7-day-block number of "yyyy-MM-dd" (consecutive weeks differ by 1). */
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

/** Delete "YYYY-MM" and "Ack_YYYY-MM" archives older than KEEP_MONTHS months (current month counts as the first). */
function pruneArchives_(ss, tz) {
  if (KEEP_MONTHS <= 0) return;
  const cutoff = shiftMonth_(Utilities.formatDate(new Date(), tz, J_MONTH), -(KEEP_MONTHS - 1));
  ss.getSheets().forEach(function (sh) {
    const name = sh.getName();
    const am = ACK_ARCHIVE_RE.exec(name);
    if ((/^\d{4}-\d{2}$/.test(name) && name < cutoff) || (am && am[1] < cutoff)) ss.deleteSheet(sh);
  });
}

// ── Sheet helpers ───────────────────────────────────────────────────────────

// ── Sheet organiser: Index sheet, tab colours, tab order ────────────────────

const INDEX_SHEET = "Index";
const INDEX_HEADER = ["กลุ่ม", "ชีต (คลิกเพื่อเปิด)", "คำอธิบาย"];

// true = hide the old-month archive sheets ("YYYY-MM", "Ack_YYYY-MM") to keep the tab bar short.
// They stay in View > Hidden sheets. Off by default: links in Index may not open a hidden sheet.
const HIDE_ARCHIVES = false;

const TAB_COLORS = {
  index: "#202124", summary: "#34A853", report: "#EA4335", ack: "#4285F4",
  day: "#9AA0A6", archive: "#5F6368", ackArchive: "#8AB4F8"
};

/** rank = tab order: 0 Index | 1 Summary | 2 Report | 3 Ack | 4 Readings_ days | 5 YYYY-MM | 6 Ack_YYYY-MM | 7 others */
function classifySheet_(name) {
  if (name === INDEX_SHEET) return { rank: 0, group: "สารบัญ", desc: "", color: TAB_COLORS.index };
  if (name === SUMMARY_SHEET) return { rank: 1, group: "หลัก", desc: "สรุปรายวัน / รายสัปดาห์ / รายเดือน", color: TAB_COLORS.summary };
  if (name === REPORT_SHEET) return { rank: 2, group: "หลัก", desc: "เหตุการณ์ผิดปกติของวันนี้", color: TAB_COLORS.report };
  if (name === ACK_SHEET) return { rank: 3, group: "หลัก", desc: "ประวัติรับทราบ / ดำเนินการ / รับทราบผลดำเนินการ เดือนปัจจุบัน", color: TAB_COLORS.ack };
  const day = /^Readings_(\d{4}-\d{2}-\d{2})$/.exec(name);
  if (day) return { rank: 4, group: "ค่าที่อ่านได้รายวัน (เดือนนี้)", desc: "ข้อมูลดิบวันที่ " + day[1], color: TAB_COLORS.day };
  if (/^\d{4}-\d{2}$/.test(name)) return { rank: 5, group: "ข้อมูลดิบเดือนเก่า", desc: "ข้อมูลดิบทั้งเดือน " + name, color: TAB_COLORS.archive };
  const ack = ACK_ARCHIVE_RE.exec(name);
  if (ack) return { rank: 6, group: "รับทราบเดือนเก่า", desc: "ประวัติรับทราบและดำเนินการ เดือน " + ack[1], color: TAB_COLORS.ackArchive };
  return { rank: 7, group: "อื่น ๆ", desc: "", color: null };
}

/**
 * Tab order: Index, Summary, Report, Ack, Readings_ days (newest first), YYYY-MM (newest first),
 * Ack_YYYY-MM (newest first), anything else. Also colours the tabs and rewrites the Index sheet.
 * Only the sheets that are out of place are moved. Purely cosmetic: callers catch errors.
 */
function organizeSheets_(ss) {
  ensureSheet_(ss, indexSpec_(), false);
  const active = ss.getActiveSheet();
  const info = ss.getSheets().map(function (sh, i) {
    const name = sh.getName();
    return { sh: sh, name: name, i: i, c: classifySheet_(name) };
  });
  const sorted = info.slice().sort(function (a, b) {
    if (a.c.rank !== b.c.rank) return a.c.rank - b.c.rank;
    if (a.c.rank >= 4 && a.c.rank <= 6) return a.name < b.name ? 1 : (a.name > b.name ? -1 : 0);  // newest first
    return a.i - b.i;
  });

  // 1) order
  const cur = info.map(function (x) { return x.name; });
  sorted.forEach(function (x, pos) {
    if (cur[pos] === x.name) return;
    try {
      const hidden = x.sh.isSheetHidden();
      if (hidden) x.sh.showSheet();                 // a hidden sheet cannot be made active
      ss.setActiveSheet(x.sh);
      ss.moveActiveSheet(pos + 1);
      cur.splice(cur.indexOf(x.name), 1);
      cur.splice(pos, 0, x.name);
      ss.setActiveSheet(active);
      if (hidden && x.sh.getSheetId() !== active.getSheetId()) x.sh.hideSheet();
    } catch (err) {
      console.error("move " + x.name + " failed: " + err);
    }
  });

  // 2) colours (+ optional hiding of old-month archives)
  info.forEach(function (x) {
    try {
      const color = x.c.color;
      if (color && String(x.sh.getTabColor() || "").toLowerCase() !== color.toLowerCase()) x.sh.setTabColor(color);
      if (HIDE_ARCHIVES && (x.c.rank === 5 || x.c.rank === 6) &&
          x.sh.getSheetId() !== active.getSheetId() && !x.sh.isSheetHidden()) x.sh.hideSheet();
    } catch (err) {
      console.error("tab " + x.name + " failed: " + err);
    }
  });

  // 3) Index
  writeIndex_(ss, sorted);
  try { ss.setActiveSheet(active); } catch (err) { /* sheet may be gone */ }
}

/** One row per sheet (except Index itself): group | clickable name | description. Skipped when nothing changed. */
function writeIndex_(ss, sorted) {
  const sh = ss.getSheetByName(INDEX_SHEET);
  if (!sh) return;
  const n = INDEX_HEADER.length;
  const rows = sorted.filter(function (x) { return x.name !== INDEX_SHEET; });
  const lastR = lastRow_(sh);

  const want = rows.map(function (x) { return x.c.group + "|" + x.name; }).join("\n");
  const have = lastR >= 2
    ? sh.getRange(2, 1, lastR - 1, 2).getValues().map(function (r) { return r[0] + "|" + r[1]; }).join("\n")
    : "";
  if (want === have) return;

  const clearTo = Math.max(lastR, rows.length + 1);
  growTo_(sh, clearTo);
  if (clearTo >= 2) sh.getRange(2, 1, clearTo - 1, n).clearContent();
  if (!rows.length) return;

  sh.getRange(2, 1, rows.length, n).setNumberFormat("@");   // "2026-10" must stay text, not become a date
  sh.getRange(2, 1, rows.length, 1).setValues(rows.map(function (x) { return [x.c.group]; }));
  sh.getRange(2, 3, rows.length, 1).setValues(rows.map(function (x) { return [x.c.desc]; }));
  sh.getRange(2, 2, rows.length, 1).setRichTextValues(rows.map(function (x) {
    return [SpreadsheetApp.newRichTextValue().setText(x.name).setLinkUrl("#gid=" + x.sh.getSheetId()).build()];
  }));
}

function indexSpec_() {
  return { name: INDEX_SHEET, header: INDEX_HEADER, bg: "#F1F3F4", index: 0,
           widths: [220, 240, 340], resetBody: true, notes: null };
}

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
           widths: [150, 200, 120, 110, 190, 280, 280], resetBody: false, notes: reportNotes_ };
}

function ackSpec_() {
  return { name: ACK_SHEET, header: ACK_HEADER, bg: "#E8F0FE", index: 3,
           widths: ACK_WIDTHS, resetBody: false, notes: ackNotes_ };
}

function ackArchiveSpec_(month) {
  return { name: ACK_ARCHIVE_PREFIX + month, header: ACK_HEADER, bg: "#C6DAFC", index: 9999,
           widths: ACK_WIDTHS, resetBody: false, notes: ackNotes_ };
}

function summarySpec_() {
  return { name: SUMMARY_SHEET, header: SUMMARY_HEADER, bg: "#E6F4EA", index: 0,
           widths: [100, 190, 200, 130, 130, 130, 130, 120, 120, 150, 120, 260], resetBody: true,
           notes: summaryNotes_ };
}

/** Run once from the editor (or via client "setup"). Migrates headers and refreshes explanation blocks. */
function setupSheets() {
  setupSheets_(SpreadsheetApp.getActiveSpreadsheet());
}

function setupSheets_(ss) {
  migrateAckSheetName_(ss);   // "Acknowledgements" -> "Ack" (before ensureSheet_ so no empty duplicate is created)
  migrateAckLayout_(ss);      // old 8-column Ack and the separate Action sheets -> one Ack layout
  migrateReportLayout_(ss);   // before ensureSheet_: the old notes block sat in column H
  ensureSheet_(ss, reportSpec_(), true);
  ensureSheet_(ss, summarySpec_(), true);
  ensureSheet_(ss, readingsSpec_(readingsName_(new Date(), ss.getSpreadsheetTimeZone())), true);
  if (ss.getSheetByName(ACK_SHEET)) ensureSheet_(ss, ackSpec_(), true);  // refresh notes only if it exists
  removeLegacySummaries_(ss);
  refreshReportBlock_(ss); // notes rewrite wipes the state block column; rebuild it
  try {
    organizeSheets_(ss);
  } catch (err) {
    console.error("organizeSheets failed: " + err);
  }
}

/** Report went through 5 / 6 / 7 / 8 table columns and the notes block moved each time.
 *  Current layout: 7 table columns, column H empty, notes from column I.
 *  Anything right of the table that does not match (old notes block, the removed 8th column) is cleared once. */
function migrateReportLayout_(ss) {
  const sh = ss.getSheetByName(REPORT_SHEET);
  if (!sh) return;
  const n = REPORT_HEADER.length;
  const lastOk = sh.getRange(1, n).getValue() === REPORT_HEADER[n - 1];
  if (lastOk && sh.getRange(1, n + 1).getValue() === "") return;       // already migrated
  const from = lastOk ? n + 1 : n;                                     // keep the 7th column when it is already right
  const cols = sh.getMaxColumns() - from + 1;
  if (cols > 0) {
    const rng = sh.getRange(1, from, sh.getMaxRows(), cols);
    if (lastOk) rng.clear(); else rng.clearContent();                  // removed column: wipe its colours too
  }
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

function dayName_(month, d) { return READINGS_PREFIX + "_" + month + "-" + pad2_(d); }

function pad2_(n) { return n < 10 ? "0" + n : String(n); }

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