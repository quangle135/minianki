#include "AnkiSyncActivity.h"

#include <GfxRenderer.h>
#include <HalClock.h>
#include <Logging.h>
#include <WiFi.h>

#include <string>
#include <vector>

#include "CrossPointSettings.h"
#include "MappedInputManager.h"
#include "SilentRestart.h"
#include "activities/ActivityManager.h"
#include "activities/network/WifiSelectionActivity.h"
#include "anki/AnkiHooks.h"
#include "components/UITheme.h"
#include "fontIds.h"

void AnkiSyncActivity::onEnter() {
  Activity::onEnter();
  std::string why;
  if (!anki::bridge::loadConfig(cfg_, why)) {
    state_ = State::NoConfig;
    detail_ = why;
    requestUpdate();
    return;
  }
  state_ = State::Syncing;
  if (WiFi.status() == WL_CONNECTED) {
    requestUpdate();
    return;
  }
  usedWifi_ = true;
  startActivityForResult(std::make_unique<WifiSelectionActivity>(renderer, mappedInput),
                         [this](const ActivityResult& result) {
                           if (result.isCancelled) {
                             leave();
                             return;
                           }
                           requestUpdate();
                         });
}

void AnkiSyncActivity::runSync() {
  if (WiFi.status() != WL_CONNECTED) {
    state_ = State::Failed;
    heading_ = "Sync failed";
    detail_ = "Not connected to Wi-Fi";
    requestUpdate();
    return;
  }
  // AnkiWeb, and so the bridge, refuse a clock more than 5 minutes off.
  detail_ = "Setting the clock...";
  requestUpdateAndWait();
  if (halClock.syncFromNTP()) {
    SETTINGS.clockHasBeenSynced = 1;
    SETTINGS.saveToFile();
  }
  // A restart inside a deck leaves the log's last answer to redo before the files go out.
  anki::repairAfterRestart();

  const anki::bridge::Outcome out = anki::bridge::run(
      cfg_,
      [this](const char* heading, const char* detail) {
        heading_ = heading;
        detail_ = detail;
        requestUpdateAndWait();
      },
      [this] {
        // The main loop does not run meanwhile: read the keys here (as FontDownloadActivity).
        mappedInput.update(true);
        cancelled_ = cancelled_ || mappedInput.isPressed(MappedInputManager::Button::Back) ||
                     mappedInput.wasPressed(MappedInputManager::Button::Back) || mappedInput.wasHomeGesture();
        return cancelled_;
      });
  if (cancelled_) {  // this press must not also leave the screen that says so
    while (mappedInput.isPressed(MappedInputManager::Button::Back)) {
      delay(20);
      mappedInput.update(true);
    }
  }
  state_ = out.ok ? State::Done : State::Failed;
  heading_ = out.ok ? "Synced" : cancelled_ ? "Sync stopped" : "Sync failed";
  detail_ = out.message.empty() ? (out.ok ? "Your decks are up to date" : "Unknown error") : out.message;
  LOG_INF("ANKISYNC", "%s: %s", heading_.c_str(), detail_.c_str());
  requestUpdate();
}

void AnkiSyncActivity::leave() {
  // Back to the decks, which load what was written. After Wi-Fi a restart also
  // gives the heap back (the reader is the Anki launcher: APP_STATE.openEpubPath).
  if (usedWifi_ || WiFi.getMode() != WIFI_MODE_NULL) {
    WiFi.disconnect(false);
    delay(30);
    silentRestartToReader();
  }
  activityManager.goToAnki();  // reached only when no restart happened
}

void AnkiSyncActivity::loop() {
  if (state_ == State::Syncing) {
    requestUpdateAndWait();
    runSync();
    return;
  }
  if (mappedInput.wasReleased(MappedInputManager::Button::Back) ||
      mappedInput.wasReleased(MappedInputManager::Button::Confirm) || mappedInput.wasPowerSingleClick()) {
    leave();
    return;
  }
  int x = 0;
  int y = 0;
  if (mappedInput.wasScreenTapped(x, y)) leave();
}

void AnkiSyncActivity::render(RenderLock&&) {
  const auto& metrics = UITheme::getInstance().getMetrics();
  const int pageWidth = renderer.getScreenWidth();
  const int pageHeight = renderer.getScreenHeight();
  renderer.clearScreen();
  GUI.drawHeader(renderer, Rect{0, metrics.topPadding, pageWidth, metrics.headerHeight}, "Sync with AnkiWeb");

  const int textWidth = pageWidth - 2 * 24;
  const int lineH = renderer.getLineHeight(UI_10_FONT_ID);
  int y = pageHeight / 2 - 40;
  if (state_ == State::NoConfig) {
    const bool missing = detail_ == anki::bridge::NO_CONFIG;
    renderer.drawCenteredText(UI_12_FONT_ID, y, missing ? "No bridge set up" : "Bridge file not usable", true,
                              EpdFontFamily::BOLD);
    y += 40;
    // The file the bridge's token command makes; the reader moves it into its settings.
    const char* help = missing ? "Put minianki-bridge.txt from your bridge in the top folder of the SD card, then "
                                 "choose Sync with AnkiWeb again."
                               : detail_.c_str();
    for (const auto& line : renderer.wrappedText(UI_10_FONT_ID, help, textWidth, 6)) {
      renderer.drawCenteredText(UI_10_FONT_ID, y, line.c_str());
      y += lineH;
    }
  } else {
    renderer.drawCenteredText(UI_12_FONT_ID, y, heading_.c_str(), true, EpdFontFamily::BOLD);
    y += 40;
    for (const auto& line : renderer.wrappedText(UI_10_FONT_ID, detail_.c_str(), textWidth, 6)) {
      renderer.drawCenteredText(UI_10_FONT_ID, y, line.c_str());
      y += lineH;
    }
  }
  const auto labels = mappedInput.mapLabels(state_ == State::Syncing ? "Stop" : "Back", "", "", "");
  GUI.drawButtonHints(renderer, labels.btn1, labels.btn2, labels.btn3, labels.btn4);
  renderer.displayBuffer();
}
