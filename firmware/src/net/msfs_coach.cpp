#include "msfs_coach.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFiClient.h>

namespace {
void parseResultObj(JsonObjectConst obj, CoachDrillResult& res) {
  res.valid = true;
  res.runId = obj["run_id"] | "";
  res.scenarioTitle = obj["scenario_title"] | "";
  res.overallScore = obj["overall_score"] | 0;
  res.outcome = obj["outcome"] | "attempted";
  res.summary = obj["summary"] | "";
  res.criteriaLines.clear();
  if (obj["criteria"].is<JsonArrayConst>()) {
    for (JsonObjectConst c : obj["criteria"].as<JsonArrayConst>()) {
      String name = c["name"] | "";
      int sc = c["score"] | 0;
      res.criteriaLines.push_back(name + ": " + String(sc) + "/100");
    }
  }
  res.weakPoints.clear();
  if (obj["weak_points"].is<JsonArrayConst>()) {
    for (const char* wp : obj["weak_points"].as<JsonArrayConst>()) {
      if (wp) res.weakPoints.push_back(String(wp));
    }
  }
}
} // namespace

bool MsfsCoachClient::fetchPlan(const String& baseUrl, std::vector<CoachScenario>& out) {
  out.clear();
  if (baseUrl.isEmpty()) return false;
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(3500);
  if (!http.begin(client, baseUrl + "/api/v1/training/plan")) return false;

  int code = http.GET();
  if (code != 200) {
    http.end();
    return false;
  }
  String body = http.getString();
  http.end();

  JsonDocument doc;
  if (deserializeJson(doc, body) != DeserializationError::Ok || !doc.is<JsonArray>()) return false;

  for (JsonObject item : doc.as<JsonArray>()) {
    JsonObject sc = item["scenario"];
    CoachScenario s;
    s.id = sc["id"] | "";
    s.stageNum = sc["stage_num"] | 1;
    s.stageName = sc["stage_name"] | "";
    s.title = sc["title"] | "";
    s.shortTitle = sc["short_title"] | s.title;
    s.briefing = sc["briefing"] | "";
    s.bestScore = item["best_score"].isNull() ? -1 : item["best_score"].as<int>();
    s.mastery = item["mastery"] | "not_started";
    if (!s.id.isEmpty()) out.push_back(s);
  }
  return !out.empty();
}

bool MsfsCoachClient::fetchState(const String& baseUrl, CoachLiveState& outState,
                                 CoachDrillResult& outLastResult) {
  outState.reachable = false;
  if (baseUrl.isEmpty()) return false;

  WiFiClient client;
  HTTPClient http;
  http.setTimeout(2000);
  if (!http.begin(client, baseUrl + "/api/v1/training/state")) return false;

  int code = http.GET();
  if (code != 200) {
    http.end();
    return false;
  }
  String body = http.getString();
  http.end();

  JsonDocument doc;
  if (deserializeJson(doc, body) != DeserializationError::Ok) return false;

  JsonObject st = doc["state"];
  outState.reachable = true;
  outState.active = st["active"] | false;
  outState.scenarioId = st["scenario_id"] | "";
  outState.scenarioTitle = st["scenario_title"] | "";
  outState.stageName = st["stage_name"] | "";
  outState.phaseLabel = st["phase_label"] | "Standby";
  outState.phaseIndex = st["phase_index"] | 0;
  outState.phaseTotal = st["phase_total"] | 0;
  outState.phaseProgressPct = st["phase_progress_pct"] | 0.0f;
  outState.elapsedS = st["elapsed_s"] | 0.0f;
  outState.liveScoreEst = st["live_score_est"] | 100;
  outState.lastRunId = st["last_run_id"] | "";

  JsonObject cue = st["primary_cue"];
  outState.severity = cue["severity"] | "ok";
  outState.cueCode = cue["code"] | "";
  outState.headline = cue["headline"] | "SELECT A DRILL";
  outState.detail = cue["detail"] | "";
  outState.spoken = cue["spoken"] | "";

  JsonObject axes = cue["axes"];
  outState.collective = axes["collective"] | "hold";
  outState.cyclicPitch = axes["cyclic_pitch"] | "hold";
  outState.cyclicRoll = axes["cyclic_roll"] | "hold";
  outState.pedal = axes["pedal"] | "hold";

  outState.targets.clear();
  if (st["targets"].is<JsonArray>()) {
    for (JsonObject t : st["targets"].as<JsonArray>()) {
      CoachTarget ct;
      ct.label = t["label"] | "";
      ct.actual = t["actual"] | "";
      ct.target = t["target"] | "";
      ct.status = t["status"] | "ok";
      outState.targets.push_back(ct);
    }
  }

  outLastResult.valid = false;
  if (!doc["last_result"].isNull() && doc["last_result"].is<JsonObject>()) {
    parseResultObj(doc["last_result"].as<JsonObjectConst>(), outLastResult);
  }
  return true;
}

bool MsfsCoachClient::startDrill(const String& baseUrl, const String& scenarioId) {
  if (baseUrl.isEmpty() || scenarioId.isEmpty()) return false;
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(3000);
  if (!http.begin(client, baseUrl + "/api/v1/training/start")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST("{\"scenario_id\":\"" + scenarioId + "\"}");
  http.end();
  return code == 200;
}

bool MsfsCoachClient::finishDrill(const String& baseUrl, CoachDrillResult& outResult) {
  outResult.valid = false;
  if (baseUrl.isEmpty()) return false;
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(4000);
  if (!http.begin(client, baseUrl + "/api/v1/training/finish")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST("{}");
  if (code != 200) {
    http.end();
    return false;
  }
  String body = http.getString();
  http.end();
  JsonDocument doc;
  if (deserializeJson(doc, body) == DeserializationError::Ok &&
      !doc["result"].isNull() && doc["result"].is<JsonObject>()) {
    parseResultObj(doc["result"].as<JsonObjectConst>(), outResult);
  }
  return true;
}

bool MsfsCoachClient::abortDrill(const String& baseUrl) {
  if (baseUrl.isEmpty()) return false;
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(3000);
  if (!http.begin(client, baseUrl + "/api/v1/training/abort")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST("{}");
  http.end();
  return code == 200;
}

bool MsfsCoachClient::syncRunToBridge(const String& baseUrl, const String& runId) {
  if (baseUrl.isEmpty() || runId.isEmpty()) return false;
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(10000);
  if (!http.begin(client, baseUrl + "/api/v1/training/runs/" + runId + "/sync")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST("{}");
  http.end();
  return code == 200;
}
