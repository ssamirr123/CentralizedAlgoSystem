/**
 * Google Apps Script for the "Daily PnL" sheet (paste into the sheet: Extensions -> Apps Script).
 * Deploy -> New deployment -> Web app, Execute as: Me, Who has access: Anyone.
 * Project Settings -> Script Properties: TOKEN = a random password (openssl rand -hex 24), same as GSHEET_TOKEN in trading/.env.
 * Writes ONE row per day to the "Daily PnL" tab: Date | Total | one column per strategy. The same date sent again
 * overwrites that row. Touches no other tab.
 */
const SHEET_NAME = 'Daily PnL';

function doPost(e) {
  let body;
  try {
    body = JSON.parse(e.postData.contents);
  } catch (err) {
    return reply_({ ok: false, error: 'bad json' });
  }
  const secret = PropertiesService.getScriptProperties().getProperty('TOKEN');
  if (!secret || body.token !== secret) return reply_({ ok: false, error: 'bad token' });
  if (!/^\d{4}-\d{2}-\d{2}$/.test(body.date || '')) return reply_({ ok: false, error: 'bad date' });

  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let sh = ss.getSheetByName(SHEET_NAME);
    if (!sh) sh = ss.insertSheet(SHEET_NAME);
    if (sh.getLastRow() === 0) {
      sh.getRange(1, 1, 1, 2).setValues([['Date', 'Total']]).setFontWeight('bold');
      sh.setFrozenRows(1);
      sh.getRange('A:A').setNumberFormat('@');
    }
    const header = sh.getRange(1, 1, 1, sh.getLastColumn()).getValues()[0].map(String);
    const values = body.values || {};
    Object.keys(values).forEach(function (k) {
      if (header.indexOf(k) < 0) {
        header.push(k);
        sh.getRange(1, header.length).setValue(k).setFontWeight('bold');
      }
    });
    const row = header.map(function (h) {
      if (h === 'Date') return body.date;
      if (h === 'Total') return Number(body.total) || 0;
      return (h in values) ? Number(values[h]) || 0 : 0;
    });
    const last = sh.getLastRow();
    let at = -1;
    if (last > 1) {
      const dates = sh.getRange(2, 1, last - 1, 1).getDisplayValues().map(function (r) { return r[0]; });
      at = dates.indexOf(body.date);
    }
    const target = at >= 0 ? at + 2 : last + 1;
    sh.getRange(target, 1).setNumberFormat('@');
    sh.getRange(target, 1, 1, row.length).setValues([row]);
    sh.getRange(target, 2, 1, row.length - 1).setNumberFormat('#,##0;[Red]-#,##0');
    return reply_({ ok: true, row: target, updated: at >= 0 });
  } finally {
    lock.releaseLock();
  }
}

function doGet() {
  return reply_({ ok: true, info: 'Daily PnL receiver is running' });
}

function reply_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
