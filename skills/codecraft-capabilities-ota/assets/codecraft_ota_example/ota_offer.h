#pragma once

#include <Arduino.h>

// The update offered by POST /check. Kept in a header because the Arduino
// prototype generator needs the type before the sketch's function prototypes.
struct Offer {
  String releaseId;
  String version;
  String sha256;
  String contentUrl;
  uint32_t size = 0;
  bool mandatory = false;
};
