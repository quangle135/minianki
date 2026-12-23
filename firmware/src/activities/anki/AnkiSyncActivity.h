#pragma once

#include <string>

#include "activities/Activity.h"
#include "anki/AnkiBridge.h"

// Menu > Sync with AnkiWeb: joins Wi-Fi, sets the clock, and syncs through the
// miniAnki bridge (anki/AnkiBridge.h). Opened after a silent restart, so no decks are
// loaded and TLS has the heap; leaving restarts back into the deck list, which
// loads what the sync wrote.
class AnkiSyncActivity final : public Activity {
 public:
  AnkiSyncActivity(GfxRenderer& renderer, MappedInputManager& mappedInput)
      : Activity("AnkiSync", renderer, mappedInput) {}

  void onEnter() override;
  void loop() override;
  void render(RenderLock&&) override;
  bool skipLoopDelay() override { return state_ == State::Syncing; }
  bool preventAutoSleep() override { return state_ == State::Syncing; }

 private:
  enum class State { NoConfig, Syncing, Done, Failed };

  void runSync();
  void leave();

  State state_ = State::Syncing;
  anki::bridge::Config cfg_;
  std::string heading_ = "Syncing with AnkiWeb";
  std::string detail_ = "Connecting...";
  bool usedWifi_ = false;
  bool cancelled_ = false;  // Back pressed while syncing
};
