/**
 * Dark Mind Lab — Exact-Time Bangkok Cloud Scheduler (Google Apps Script)
 * 100% FREE forever, runs 24/7 on Google Cloud (Mac can be OFF), 0 Zapier tasks!
 * Fires GitHub Actions `workflow_dispatch` within 0-4 minutes of exact Asia/Bangkok times
 * (eliminating GitHub Actions' 7-8 hour free cron queue delay!).
 *
 * One-time setup:
 * 1. Project Settings -> Script Properties -> Add:
 *      Property: GH_TOKEN
 *      Value:    <paste your GitHub token with workflow scope>
 * 2. Select function `installExactScheduler` -> click Run -> Allow permissions once.
 */

const REPO = "wongsiriphakorn-creator/dark-mind-lab-cloud";

// Exact Asia/Bangkok (UTC+7) triggers — starts 5-12 min early so clips arrive RIGHT ON TIME!
const SCHEDULE = [
  // Mission Reels (5/day -> arrives ~08:00, 10:30, 14:00, 16:30, 20:30 BKK)
  { id: "mr_0800", hour: 7,  min: 55, workflow: "mission-reels-2027.yml", inputs: { force_run: "false", dry_run: "false", slot: "08:00" } },
  { id: "mr_1030", hour: 10, min: 25, workflow: "mission-reels-2027.yml", inputs: { force_run: "false", dry_run: "false", slot: "10:30" } },
  { id: "mr_1400", hour: 13, min: 55, workflow: "mission-reels-2027.yml", inputs: { force_run: "false", dry_run: "false", slot: "14:00" } },
  { id: "mr_1630", hour: 16, min: 25, workflow: "mission-reels-2027.yml", inputs: { force_run: "false", dry_run: "false", slot: "16:30" } },
  { id: "mr_2030", hour: 20, min: 25, workflow: "mission-reels-2027.yml", inputs: { force_run: "false", dry_run: "false", slot: "20:30" } },
  // Long-Form 5-min Dual Videos (2/day -> publishes ~12:00 & ~18:00 BKK)
  { id: "ep_1200", hour: 11, min: 48, workflow: "daily-publish.yml",      inputs: { dry_run: "false", targets: "youtube,facebook", slot: "12:00-BKK" } },
  { id: "ep_1800", hour: 17, min: 48, workflow: "daily-publish.yml",      inputs: { dry_run: "false", targets: "youtube,facebook", slot: "18:00-BKK" } },
];

function exactTimeDispatcher() {
  const props = PropertiesService.getScriptProperties();
  const token = (props.getProperty("GH_TOKEN") || "").trim();
  if (!token) {
    throw new Error("Missing GH_TOKEN in Script Properties!");
  }

  const now = new Date();
  const dateStr = Utilities.formatDate(now, "Asia/Bangkok", "yyyy-MM-dd");
  const curHour = parseInt(Utilities.formatDate(now, "Asia/Bangkok", "H"), 10);
  const curMin  = parseInt(Utilities.formatDate(now, "Asia/Bangkok", "m"), 10);
  const curTotal = curHour * 60 + curMin;

  for (const job of SCHEDULE) {
    const targetTotal = job.hour * 60 + job.min;
    if (curTotal >= targetTotal && curTotal <= targetTotal + 14) {
      const lockKey = "FIRED_" + job.id;
      if (props.getProperty(lockKey) === dateStr) {
        continue;
      }
      const ok = dispatchWorkflow(token, job.workflow, job.inputs);
      if (ok) {
        props.setProperty(lockKey, dateStr);
        Logger.log("[DISPATCHED] " + job.id + " (" + job.workflow + ") at " + curHour + ":" + String(curMin).padStart(2, "0") + " BKK");
      }
    }
  }
}

function dispatchWorkflow(token, workflowFile, inputs) {
  const url = "https://api.github.com/repos/" + REPO + "/actions/workflows/" + workflowFile + "/dispatches";
  const resp = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    headers: {
      "Authorization": "Bearer " + token,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "DarkMindLab-ExactScheduler/1.0"
    },
    payload: JSON.stringify({ ref: "main", inputs: inputs }),
    muteHttpExceptions: true
  });
  const code = resp.getResponseCode();
  if (code === 204) return true;
  Logger.log("[ERROR] Dispatch failed (" + code + "): " + resp.getContentText());
  return false;
}

function installExactScheduler() {
  ScriptApp.getProjectTriggers().forEach(function(t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger("exactTimeDispatcher").timeBased().everyMinutes(5).create();
  const token = (PropertiesService.getScriptProperties().getProperty("GH_TOKEN") || "").trim();
  if (!token) {
    Logger.log("Trigger installed! Next: add GH_TOKEN in Project Settings -> Script Properties.");
    return;
  }
  const r = UrlFetchApp.fetch("https://api.github.com/repos/" + REPO, {
    headers: { "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json" },
    muteHttpExceptions: true
  });
  Logger.log("[VERIFIED] Exact-Time Trigger Active! GitHub Repo API HTTP " + r.getResponseCode());
}
