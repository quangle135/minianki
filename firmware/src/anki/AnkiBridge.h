#pragma once

#include <cstddef>
#include <functional>
#include <string>

// miniAnki's AnkiWeb bridge client (bridge/PROTOCOL.md): uploads the reader's
// export.json, sending.json, state.json and reviews.log, waits while the bridge syncs
// with AnkiWeb, merges and converts, then carries out the bridge's plan of file
// changes in order, noting how far it got in PROGRESS_PATH so that a sync cut short
// is reported on the next one.
namespace anki::bridge {

// "url=https://..." and "token=..." lines (written by the bridge's token command).
// "verify=0" skips the certificate check (only for a bridge without Let's Encrypt).
// The user drops DROP_PATH on the card; loadConfig moves it to CONFIG_PATH, which
// File Transfer and plugins do not hand out (network/ProtectedPaths.h).
constexpr const char* DROP_PATH = "/minianki-bridge.txt";
constexpr const char* CONFIG_PATH = "/.crosspoint/anki-bridge.txt";
constexpr const char* PROGRESS_PATH = "/.crosspoint/anki-bridge-progress";
constexpr const char* LISTING_PATH = "/.crosspoint/anki-bridge-listing";  // the upload's /anki listing
constexpr const char* NO_CONFIG = "No bridge set up";  // loadConfig's reason when there is no file at all

struct Config {
  std::string url;  // no trailing slash
  std::string token;
  bool verify = true;
};

// False with the reason in `why` (NO_CONFIG, or what is wrong in the file).
bool loadConfig(Config& cfg, std::string& why);

struct Outcome {
  bool ok = false;
  std::string message;  // the bridge's summary, or why it stopped
  size_t steps = 0;     // plan steps carried out
};

// Shown while it runs: a heading ("Syncing with AnkiWeb") and a detail line.
using Status = std::function<void(const char* heading, const char* detail)>;

// Asked often while it runs; true stops the sync, which the next one finishes.
using Cancelled = std::function<bool()>;

// Blocking: the whole sync. Wi-Fi must be connected.
Outcome run(const Config& cfg, const Status& status, const Cancelled& cancelled);

}  // namespace anki::bridge
