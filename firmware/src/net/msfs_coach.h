#pragma once

#include <Arduino.h>
#include <vector>

struct CoachScenario {
  String id;
  int stageNum = 1;
  String stageName;
  String title;
  String shortTitle;
  String briefing;
  int bestScore = -1;
  String mastery = "not_started";
};

struct CoachTarget {
  String label;
  String actual;
  String target;
  String status; // ok | caution | warning
};

struct CoachLiveState {
  bool reachable = false;
  bool active = false;
  String scenarioId;
  String scenarioTitle;
  String stageName;
  String phaseLabel;
  int phaseIndex = 0;
  int phaseTotal = 0;
  float phaseProgressPct = 0.0f;
  float elapsedS = 0.0f;
  int liveScoreEst = 100;
  String severity = "ok"; // ok | advisory | caution | warning
  String cueCode;
  String headline = "STANDBY";
  String detail;
  String spoken;
  String collective = "hold";   // up | down | hold
  String cyclicPitch = "hold";  // forward | aft | hold
  String cyclicRoll = "hold";   // left | right | hold
  String pedal = "hold";        // left | right | hold
  String lastRunId;
  std::vector<CoachTarget> targets;
};

struct CoachDrillResult {
  bool valid = false;
  String runId;
  String scenarioTitle;
  int overallScore = 0;
  String outcome; // mastered | passed | attempted
  String summary;
  std::vector<String> criteriaLines;
  std::vector<String> weakPoints;
};

class MsfsCoachClient {
 public:
  bool fetchPlan(const String& baseUrl, std::vector<CoachScenario>& out);
  bool fetchState(const String& baseUrl, CoachLiveState& outState, CoachDrillResult& outLastResult);
  bool startDrill(const String& baseUrl, const String& scenarioId);
  bool finishDrill(const String& baseUrl, CoachDrillResult& outResult);
  bool abortDrill(const String& baseUrl);
  bool syncRunToBridge(const String& baseUrl, const String& runId);
};
