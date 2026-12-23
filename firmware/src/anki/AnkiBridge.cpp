#include "AnkiBridge.h"

#include <Arduino.h>
#include <HalStorage.h>
#include <Logging.h>
#include <Memory.h>
#include <SecureHttpClient.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <memory>
#include <utility>
#include <vector>

#include "network/HttpDownloader.h"
#include "network/WifiPowerSaveGuard.h"
#include "util/TaskWatchdog.h"

namespace anki::bridge {
namespace {

// Let's Encrypt's RSA root (bridge/Caddyfile asks for an RSA certificate, whose
// chain ends here). SHA-256 96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6.
const char ISRG_ROOT_X1[] =
    "-----BEGIN CERTIFICATE-----\n"
    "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\n"
    "-----END CERTIFICATE-----\n";

constexpr uint32_t HTTP_TIMEOUT_MS = 60000;
constexpr size_t COPY_CHUNK = 4096;
constexpr size_t PAGE = 50;           // plan steps fetched per request (PROTOCOL.md caps it at 50)
constexpr size_t PROGRESS_EVERY = 8;  // steps between progress-file writes (fewer reported is safe)
constexpr uint32_t POLL_MS = 2000;
constexpr uint32_t STATUS_EVERY_MS = 4000;        // e-ink: at most one detail refresh this often
constexpr size_t MAX_SMALL_BODY = 16 * 1024;      // job and step-page answers
constexpr size_t MAX_NAMES_BODY = 64 * 1024;      // a K step's names (one per deck folder at most)
constexpr int TOO_LARGE = -2;                     // Session status: an answer over its cap
constexpr uint32_t REQUEST_MS = 2 * 60 * 1000;    // one small request, all of it
constexpr uint32_t TRANSFER_MS = 10 * 60 * 1000;  // the upload, or one file
constexpr uint32_t JOB_MS = 20 * 60 * 1000;       // the bridge's whole sync with AnkiWeb

// The files of /anki the bridge reads (wifi.pull's set).
constexpr const char* SNAPSHOT_FILES[] = {"export.json", "sending.json", "state.json", "reviews.log"};

std::string trimmed(std::string s) {
  while (!s.empty() && (s.back() == '\r' || s.back() == '\n' || s.back() == ' ' || s.back() == '\t')) s.pop_back();
  size_t i = 0;
  while (i < s.size() && (s[i] == ' ' || s[i] == '\t')) i++;
  return s.substr(i);
}

// "key\tvalue" lines.
std::string field(const std::string& body, const char* key) {
  const size_t klen = strlen(key);
  for (size_t pos = 0; pos < body.size();) {
    size_t end = body.find('\n', pos);
    if (end == std::string::npos) end = body.size();
    if (end - pos > klen && body.compare(pos, klen, key) == 0 && body[pos + klen] == '\t') {
      return body.substr(pos + klen + 1, end - pos - klen - 1);
    }
    pos = end + 1;
  }
  return {};
}

// A plan may only touch what an export writes: a bridge that went wrong must not
// reach the reader's books.
bool allowedPath(const std::string& p) {
  if (p.empty() || p[0] != '/' || p.find("/..") != std::string::npos || p.find("\\") != std::string::npos) return false;
  const auto under = [&p](const char* top) {
    const size_t n = strlen(top);
    return p.compare(0, n, top) == 0 && (p.size() == n || p[n] == '/');
  };
  return under("/anki") || under("/.fonts/X3Anki") || p == "/Anki.x3anki";
}

std::string parentOf(const std::string& p) {
  const size_t slash = p.rfind('/');
  return slash == 0 || slash == std::string::npos ? "/" : p.substr(0, slash);
}

void saveProgress(const std::string& plan, size_t done) {
  Storage.ensureDirectoryExists("/.crosspoint");
  char line[64];
  snprintf(line, sizeof(line), "%s\t%u\n", plan.c_str(), static_cast<unsigned>(done));
  if (!Storage.writeFile(PROGRESS_PATH, String(line))) LOG_ERR("BRIDGE", "cannot write %s", PROGRESS_PATH);
}

void loadProgress(std::string& plan, size_t& done) {
  plan.clear();
  done = 0;
  const String raw = Storage.readFile(PROGRESS_PATH);
  const int tab = raw.indexOf('\t');
  if (tab <= 0 || tab > 32) return;
  plan = raw.substring(0, tab).c_str();
  done = static_cast<size_t>(strtoul(raw.c_str() + tab + 1, nullptr, 10));
}

// The upload body (PROTOCOL.md section 1): parts read straight from the SD card.
struct Part {
  std::string header;   // "<name>\t<size>\n"
  std::string inline_;  // the listing
  std::string path;     // or a file of /anki
  size_t size = 0;
};

struct Upload {
  std::vector<Part> parts;
  size_t total = 0;
  // Reading state: the part and the open file at `pos`.
  size_t pos = 0, part = 0, inPart = 0;
  HalFile file;

  void add(const std::string& name, std::string data, const std::string& path, size_t size) {
    Part p;
    p.size = path.empty() ? data.size() : size;
    p.header = name + "\t" + std::to_string(p.size) + "\n";
    p.inline_ = std::move(data);
    p.path = path;
    total += p.header.size() + p.size;
    parts.push_back(std::move(p));
  }

  void rewind() {
    if (file) file.close();
    pos = part = inPart = 0;
  }

  // SecureHttpClient::BodyReader: exactly `len` bytes at `offset`, or 0.
  static size_t read(void* ctx, size_t offset, uint8_t* out, size_t len) {
    auto* u = static_cast<Upload*>(ctx);
    if (offset != u->pos) {
      if (offset != 0) return 0;  // the client only restarts from zero
      u->rewind();
    }
    size_t got = 0;
    while (got < len && u->part < u->parts.size()) {
      Part& p = u->parts[u->part];
      const size_t hlen = p.header.size();
      if (u->inPart < hlen) {
        const size_t n = std::min(len - got, hlen - u->inPart);
        memcpy(out + got, p.header.data() + u->inPart, n);
        got += n;
        u->inPart += n;
      } else if (u->inPart < hlen + p.size) {
        const size_t at = u->inPart - hlen;
        const size_t want = std::min(len - got, p.size - at);
        if (p.path.empty()) {
          memcpy(out + got, p.inline_.data() + at, want);
        } else {
          if (!u->file && (!Storage.openFileForRead("BRIDGE", p.path, u->file) || !u->file.seekSet(at))) return 0;
          if (u->file.read(out + got, want) != static_cast<int>(want)) return 0;
        }
        got += want;
        u->inPart += want;
      }
      if (u->inPart >= hlen + p.size) {
        if (u->file) u->file.close();
        u->part++;
        u->inPart = 0;
      }
    }
    u->pos += got;
    return got == len ? got : 0;
  }
};

// Every entry under /anki, one line each, into LISTING_PATH: thousands of images do
// not fit in RAM. The bridge then knows which images the reader already has.
bool writeListing(size_t& size) {
  HalFile out;
  Storage.ensureDirectoryExists("/.crosspoint");
  if (!Storage.openFileForWrite("BRIDGE", LISTING_PATH, out)) return false;
  std::vector<std::string> todo = {""};  // folders below /anki still to list ("" is /anki)
  char name[128];
  bool ok = true;
  while (ok && !todo.empty()) {
    const std::string rel = std::move(todo.back());
    todo.pop_back();
    HalFile dir = Storage.open(rel.empty() ? "/anki" : ("/anki/" + rel).c_str());
    if (!dir || !dir.isDirectory()) continue;
    for (HalFile f = dir.openNextFile(); f; f = dir.openNextFile()) {
      if (f.getName(name, sizeof(name)) == 0) continue;
      const std::string path = rel.empty() ? name : rel + "/" + name;
      const bool isDir = f.isDirectory();
      const std::string line = path + (isDir ? "\td\t0\n" : "\tf\t" + std::to_string(f.fileSize()) + "\n");
      f.close();
      if (isDir) todo.push_back(path);
      if (out.write(reinterpret_cast<const uint8_t*>(line.data()), line.size()) != line.size()) {
        ok = false;
        break;
      }
      resetTaskWatchdogIfSubscribed();
    }
    dir.close();
  }
  size = out.fileSize();
  out.close();
  return ok;
}

// The /anki listing and files the bridge needs; false only when the SD card cannot be used.
bool buildUpload(Upload& up) {
  if (!Storage.exists("/anki")) return true;  // no /anki: a first sync (no listing part)
  size_t listingSize = 0;
  if (!writeListing(listingSize)) return false;
  up.add("listing", "", LISTING_PATH, listingSize);
  for (const char* n : SNAPSHOT_FILES) {
    const std::string path = std::string("/anki/") + n;
    HalFile f;
    if (!Storage.openFileForRead("BRIDGE", path, f)) continue;
    const size_t size = f.fileSize();
    f.close();
    up.add(n, "", path, size);
  }
  return true;
}

class Session {
 public:
  Session(const Config& cfg, const Cancelled& cancelled) : cfg_(cfg), cancelled_(cancelled) {
    http_.setTimeout(HTTP_TIMEOUT_MS);
    http_.setUserAgent("miniAnki-" CROSSPOINT_VERSION);
    if (cfg.verify) {
      http_.setCACert(ISRG_ROOT_X1);
    } else {
      http_.setInsecure();
    }
  }
  ~Session() { http_.end(); }

  // A request with a text answer of at most `cap` bytes. Returns the status (-1: no
  // answer in time, TOO_LARGE: over `cap`).
  int request(const char* method, const std::string& path, std::string& body, const uint8_t* payload = nullptr,
              size_t payloadLen = 0, size_t cap = MAX_SMALL_BODY) {
    if (!begin(path)) return -1;
    body.clear();
    bool tooBig = false;
    const uint32_t until = millis() + REQUEST_MS;
    const int st = http_.sendRequest(
        method, payload, payloadLen,
        [&](const uint8_t* d, size_t n) {
          if (body.size() + n > cap) {
            tooBig = true;
            return false;
          }
          body.append(reinterpret_cast<const char*>(d), n);
          return true;
        },
        [this, until] { return stop(until); });
    if (tooBig) return TOO_LARGE;
    if (st > 0 && !http_.responseComplete()) return -1;
    return st;
  }

  int upload(const std::string& path, Upload& up, const std::vector<std::pair<std::string, std::string>>& headers,
             std::string& body) {
    if (!begin(path)) return -1;
    for (const auto& h : headers) http_.addHeader(h.first, h.second);
    http_.addHeader("Content-Type", "application/octet-stream");
    body.clear();
    const uint32_t until = millis() + TRANSFER_MS;
    const auto onData = [&](const uint8_t* d, size_t n) {
      if (body.size() + n > MAX_SMALL_BODY) return false;
      body.append(reinterpret_cast<const char*>(d), n);
      return true;
    };
#ifdef SIMULATOR
    // The simulator's client has no streamed body: the host has the memory.
    std::string all(up.total, '\0');
    if (up.total && Upload::read(&up, 0, reinterpret_cast<uint8_t*>(&all[0]), up.total) != up.total) return -1;
    const int st = http_.sendRequest("POST", reinterpret_cast<const uint8_t*>(all.data()), all.size(), onData,
                                     [this, until] { return stop(until); });
#else
    // Streamed from the SD card: the log and export can be far larger than a free heap block.
    const int st =
        http_.sendRequestStream("POST", up.total, &Upload::read, &up, onData, [this, until] { return stop(until); });
#endif
    if (st > 0 && !http_.responseComplete()) return -1;
    return st;
  }

  // GET into `dest` through `dest.part`; true only with exactly `size` bytes written.
  bool download(const std::string& path, const std::string& dest, size_t size, std::string& why) {
    const std::string part = dest + ".part";
    Storage.ensureDirectoryExists(parentOf(dest).c_str());
    HalFile out;
    if (!Storage.openFileForWrite("BRIDGE", part, out)) {
      why = "Cannot write to the SD card";
      return false;
    }
    if (!begin(path)) {
      out.close();
      Storage.remove(part.c_str());
      why = "The bridge address is not valid";
      return false;
    }
#ifndef SIMULATOR
    http_.setReserveFullRecord(size > COPY_CHUNK);
#endif
    size_t written = 0;
    bool tooLong = false;
    bool writeFailed = false;
    const uint32_t until = millis() + TRANSFER_MS;
    const int st = http_.GET(
        [&](const uint8_t* d, size_t n) {
          if (http_.getStatus() != 200) return true;  // an error body: read, not written
          if (written + n > size) {
            tooLong = true;
            return false;
          }
          if (out.write(d, n) != n) {
            writeFailed = true;
            return false;
          }
          written += n;
          resetTaskWatchdogIfSubscribed();
          return true;
        },
        [this, until] { return stop(until); });
#ifndef SIMULATOR
    http_.setReserveFullRecord(false);
#endif
    out.close();
    const bool ok = st == 200 && !tooLong && !writeFailed && written == size && http_.responseComplete();
    if (!ok) {
      Storage.remove(part.c_str());
      why = st == 410     ? "The bridge started another sync: sync again"
            : writeFailed ? "Cannot write to the SD card (full?)"
            : st < 0      ? "The connection to the bridge dropped"
                          : "A file from the bridge was not the expected size";
      return false;
    }
    if (!Storage.replaceFile(part.c_str(), dest.c_str())) {
      Storage.remove(part.c_str());
      why = "Cannot write to the SD card";
      return false;
    }
    return true;
  }

 private:
  bool stop(uint32_t until) { return cancelled_() || static_cast<int32_t>(millis() - until) > 0; }

  bool begin(const std::string& path) {
    if (!http_.begin(cfg_.url + path)) return false;
    http_.addHeader("Authorization", "Bearer " + cfg_.token);
    return true;
  }

  const Config& cfg_;
  const Cancelled& cancelled_;
  freeink::SecureHttpClient http_;
};

// One message per failed request, for the reader's screen.
std::string failure(int status, const std::string& body, const char* what) {
  if (status == TOO_LARGE)
    return std::string("The bridge sent more than the reader can take (") + what + "): update miniAnki";
  if (status < 0) return std::string("Cannot reach the bridge (") + what + "): check Wi-Fi and the address";
  if (status == 401) return "The bridge token is wrong: make a new one on the bridge and replace minianki-bridge.txt";
  std::string msg = field(body, "error");
  if (msg.empty()) msg = field(body, "message");
  if (msg.empty()) msg = std::string("The bridge answered ") + std::to_string(status) + " (" + what + ")";
  return msg;
}

bool removeTree(const std::string& p) {
  HalFile f = Storage.open(p.c_str());
  if (!f) return true;
  const bool isDir = f.isDirectory();
  f.close();
  return isDir ? Storage.removeDir(p.c_str()) : Storage.remove(p.c_str());
}

// One plan step (PROTOCOL.md section 3). `keep`: a K step's names.
bool applyStep(Session& s, const std::string& plan, size_t index, const std::string& line,
               const std::vector<std::string>& keep, std::string& why) {
  const char kind = line[0];
  const size_t t1 = line.find('\t');
  const size_t t2 = t1 == std::string::npos ? std::string::npos : line.find('\t', t1 + 1);
  const std::string path =
      t1 == std::string::npos ? "" : line.substr(t1 + 1, t2 == std::string::npos ? t2 : t2 - t1 - 1);
  if (!allowedPath(path)) {
    why = "The bridge asked for a file outside the Anki folders";
    LOG_ERR("BRIDGE", "refused step %u: %s", static_cast<unsigned>(index), line.c_str());
    return false;
  }
  switch (kind) {
    case 'P': {
      const size_t size = t2 == std::string::npos ? 0 : strtoul(line.c_str() + t2 + 1, nullptr, 10);
      return s.download("/api/plan/" + plan + "/file/" + std::to_string(index), path, size, why);
    }
    case 'D':
      if (Storage.exists(path.c_str()) && !Storage.remove(path.c_str())) {
        why = "Cannot delete a file on the SD card";
        return false;
      }
      return true;
    case 'M':
      if (!Storage.ensureDirectoryExists(path.c_str())) {
        why = "Cannot make a folder on the SD card";
        return false;
      }
      return true;
    case 'R':
      if (!removeTree(path)) {
        why = "Cannot delete a folder on the SD card";
        return false;
      }
      return true;
    case 'K': {
      HalFile dir = Storage.open(path.c_str());
      if (!dir || !dir.isDirectory()) return true;
      std::vector<std::string> drop;
      char name[128];
      for (HalFile f = dir.openNextFile(); f; f = dir.openNextFile()) {
        if (f.getName(name, sizeof(name)) == 0) continue;
        f.close();
        bool kept = false;
        for (const auto& k : keep) kept = kept || k == name;
        if (!kept) drop.push_back(path + "/" + name);
      }
      dir.close();
      for (const auto& d : drop) {
        resetTaskWatchdogIfSubscribed();
        if (!removeTree(d)) {
          why = "Cannot delete old files on the SD card";
          return false;
        }
      }
      return true;
    }
    default:
      why = "This bridge is newer than the firmware: update miniAnki";
      return false;
  }
}

}  // namespace

namespace {
bool parseConfig(const String& raw, Config& cfg, std::string& why) {
  cfg = Config{};
  int start = 0;
  while (start < static_cast<int>(raw.length())) {
    int end = raw.indexOf('\n', start);
    if (end < 0) end = raw.length();
    const std::string line = trimmed(raw.substring(start, end).c_str());
    start = end + 1;
    const size_t eq = line.find('=');
    if (line.empty() || line[0] == '#' || eq == std::string::npos) continue;
    const std::string key = trimmed(line.substr(0, eq));
    const std::string value = trimmed(line.substr(eq + 1));
    if (key == "url") cfg.url = value;
    if (key == "token") cfg.token = value;
    if (key == "verify") cfg.verify = value != "0";
  }
  while (!cfg.url.empty() && cfg.url.back() == '/') cfg.url.pop_back();
  if (cfg.url.compare(0, 8, "https://") != 0 && cfg.url.compare(0, 7, "http://") != 0) {
    why = "The url line in minianki-bridge.txt must start with https://";
    return false;
  }
  if (cfg.token.empty()) {
    why = "No token in minianki-bridge.txt";
    return false;
  }
  return true;
}
}  // namespace

bool loadConfig(Config& cfg, std::string& why) {
  if (Storage.exists(DROP_PATH)) {
    // A new file from the bridge: kept where File Transfer cannot hand it out.
    const String raw = Storage.readFile(DROP_PATH);
    if (!parseConfig(raw, cfg, why)) return false;
    Storage.ensureDirectoryExists("/.crosspoint");
    if (!Storage.writeFile(CONFIG_PATH, raw)) {
      why = "Cannot write to the SD card";
      return false;
    }
    Storage.remove(DROP_PATH);
    return true;
  }
  if (!Storage.exists(CONFIG_PATH)) {
    why = NO_CONFIG;
    return false;
  }
  return parseConfig(Storage.readFile(CONFIG_PATH), cfg, why);
}

namespace {
Outcome runSteps(const Config& cfg, const Status& status, const Cancelled& cancelled) {
  Outcome out;
  // As the other TLS users (CatalogActivity): a handshake below this fails part-way.
  if (ESP.getFreeHeap() < HttpDownloader::MIN_TLS_FREE_HEAP ||
      ESP.getMaxAllocHeap() < HttpDownloader::MIN_TLS_MAX_ALLOC) {
    LOG_ERR("BRIDGE", "heap %u, largest block %u", static_cast<unsigned>(ESP.getFreeHeap()),
            static_cast<unsigned>(ESP.getMaxAllocHeap()));
    out.message = "Not enough memory: restart the reader";
    return out;
  }
  WifiPowerSaveGuard psGuard;
  auto session = makeUniqueNoThrow<Session>(cfg, cancelled);
  auto up = makeUniqueNoThrow<Upload>();
  if (!session || !up) {
    out.message = "Not enough memory: restart the reader";
    return out;
  }
  std::string plan;
  size_t done = 0;
  loadProgress(plan, done);

  status("Syncing with AnkiWeb", "Reading the reader's files...");
  if (!buildUpload(*up)) {
    out.message = "Cannot read the SD card";
    return out;
  }
  status("Syncing with AnkiWeb", "Sending your reviews to the bridge...");
  const std::vector<std::pair<std::string, std::string>> headers = {
      {"X-Minianki-Version", CROSSPOINT_VERSION},
      {"X-Minianki-Time", std::to_string(static_cast<long long>(time(nullptr)))},
      {"X-Minianki-Plan", plan},
      {"X-Minianki-Done", std::to_string(done)}};
  std::string body;
  int st = session->upload("/api/sync", *up, headers, body);
  up.reset();  // its file handle is not needed again
  Storage.remove(LISTING_PATH);
  if (st != 200) {
    out.message = failure(st, body, "upload");
    return out;
  }
  const std::string job = field(body, "job");

  // Wait for the bridge (AnkiWeb, merge, convert).
  uint32_t lastShown = 0;
  std::string step;
  const uint32_t jobUntil = millis() + JOB_MS;
  while (true) {
    if (static_cast<int32_t>(millis() - jobUntil) > 0) {
      out.message = "The bridge took over 20 minutes: sync again later";
      return out;
    }
    st = session->request("GET", "/api/job/" + job, body);
    if (st != 200) {
      out.message = failure(st, body, "waiting");
      return out;
    }
    const std::string state = field(body, "state");
    if (state == "error") {
      out.message = field(body, "message");
      return out;
    }
    if (state == "done") break;
    const std::string now = field(body, "step");
    if (now != step && millis() - lastShown >= STATUS_EVERY_MS) {
      step = now;
      lastShown = millis();
      status("Syncing with AnkiWeb", step.c_str());
    }
    const uint32_t until = millis() + POLL_MS;
    while (static_cast<int32_t>(until - millis()) > 0) {
      if (cancelled()) return out;
      resetTaskWatchdogIfSubscribed();
      delay(50);
    }
  }
  plan = field(body, "plan");
  const size_t count = strtoul(field(body, "count").c_str(), nullptr, 10);
  out.message = field(body, "summary");
  saveProgress(plan, 0);

  // Carry out the plan.
  std::vector<std::string> lines;
  std::vector<std::string> keep;
  size_t index = 0;
  lastShown = 0;
  while (index < count) {
    st = session->request(
        "GET", "/api/plan/" + plan + "/steps?from=" + std::to_string(index) + "&count=" + std::to_string(PAGE), body);
    if (st != 200 || body.empty()) {
      saveProgress(plan, index);
      out.message = failure(st, body, "transfer");
      return out;
    }
    lines.clear();
    for (size_t pos = 0; pos < body.size();) {
      size_t end = body.find('\n', pos);
      if (end == std::string::npos) end = body.size();
      lines.emplace_back(body, pos, end - pos);
      pos = end + 1;
    }
    body.clear();
    body.shrink_to_fit();
    const size_t pageStart = index;
    for (size_t i = 0; i < lines.size() && index < count;) {
      const std::string& line = lines[i++];
      if (line.empty()) continue;
      keep.clear();
      if (line[0] == 'K') {  // its names come on their own (a deck list can be long)
        std::string names;
        const int ks = session->request("GET", "/api/plan/" + plan + "/file/" + std::to_string(index), names, nullptr,
                                        0, MAX_NAMES_BODY);
        if (ks != 200) {
          saveProgress(plan, index);
          out.message = failure(ks, names, "transfer");
          return out;
        }
        for (size_t pos = 0; pos < names.size();) {
          size_t end = names.find('\n', pos);
          if (end == std::string::npos) end = names.size();
          if (end > pos) keep.emplace_back(names, pos, end - pos);
          pos = end + 1;
        }
      }
      if (millis() - lastShown >= STATUS_EVERY_MS) {
        lastShown = millis();
        char detail[48];
        snprintf(detail, sizeof(detail), "Updating the decks: %u of %u", static_cast<unsigned>(index + 1),
                 static_cast<unsigned>(count));
        status("Syncing with AnkiWeb", detail);
      }
      std::string why;
      if (!applyStep(*session, plan, index, line, keep, why)) {
        saveProgress(plan, index);
        out.message = why;
        return out;
      }
      index++;
      out.steps = index;
      if (index < count && cancelled()) {
        saveProgress(plan, index);
        return out;
      }
      // Also at once after the export's own files: the bridge then knows the new export is here.
      if (index % PROGRESS_EVERY == 0 || line.find("/anki/export.json") != std::string::npos ||
          line.find("/anki/sending.json") != std::string::npos) {
        saveProgress(plan, index);
      }
      resetTaskWatchdogIfSubscribed();
    }
    if (index == pageStart) {  // a page without steps: never ask for it again
      saveProgress(plan, index);
      out.message = "The bridge sent an empty transfer page: sync again";
      return out;
    }
  }
  saveProgress(plan, count);
  const std::string n = std::to_string(count);
  st = session->request("POST", "/api/plan/" + plan + "/done", body, reinterpret_cast<const uint8_t*>(n.data()),
                        n.size());
  if (st != 200) LOG_ERR("BRIDGE", "done report failed (%d): the next sync reports it", st);
  out.ok = true;
  return out;
}
}  // namespace

Outcome run(const Config& cfg, const Status& status, const Cancelled& cancelled) {
  Outcome out = runSteps(cfg, status, cancelled);
  // Whatever request the cancel cut short, that is not a connection problem.
  if (!out.ok && cancelled()) out.message = "Stopped. Your reviews are safe: sync again to finish.";
  return out;
}

}  // namespace anki::bridge
