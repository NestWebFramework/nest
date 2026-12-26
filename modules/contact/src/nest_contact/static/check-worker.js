/* check-worker.js: finds the number n for which sha256(stamp + ":" + n) begins with `bits` zero bits.
   A SHA-256 of its own (crypto.subtle is only there on https), in a worker: the page stays free to write in. */
"use strict";
var K = new Int32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]);
var START = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
var w = new Int32Array(64);

/* one block of 64 bytes, beginning at `at`, taken into the state h */
function block(h, bytes, at) {
  var i, x, y, t, u;
  for (i = 0; i < 16; i++, at += 4) w[i] = bytes[at] << 24 | bytes[at + 1] << 16 | bytes[at + 2] << 8 | bytes[at + 3];
  for (; i < 64; i++) {
    x = w[i - 15]; y = w[i - 2];
    w[i] = (w[i - 16] + w[i - 7] + ((x >>> 7 | x << 25) ^ (x >>> 18 | x << 14) ^ x >>> 3)
      + ((y >>> 17 | y << 15) ^ (y >>> 19 | y << 13) ^ y >>> 10)) | 0;
  }
  var a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], j = h[7];
  for (i = 0; i < 64; i++) {
    t = (j + ((e >>> 6 | e << 26) ^ (e >>> 11 | e << 21) ^ (e >>> 25 | e << 7)) + (e & f ^ ~e & g) + K[i] + w[i]) | 0;
    u = (((a >>> 2 | a << 30) ^ (a >>> 13 | a << 19) ^ (a >>> 22 | a << 10)) + (a & b ^ a & c ^ b & c)) | 0;
    j = g; g = f; f = e; e = (d + t) | 0; d = c; c = b; b = a; a = (t + u) | 0;
  }
  h[0] = h[0] + a | 0; h[1] = h[1] + b | 0; h[2] = h[2] + c | 0; h[3] = h[3] + d | 0;
  h[4] = h[4] + e | 0; h[5] = h[5] + f | 0; h[6] = h[6] + g | 0; h[7] = h[7] + j | 0;
}

function find(stamp, bits) {
  var said = stamp + ":", start = said.length, h = new Int32Array(8), bytes, digits = 0, blocks, i, k, n, length;
  for (n = 0; ; n++) {
    var number = String(n);
    if (number.length !== digits) { /* a digit more: the words before it and the padding, laid out again */
      digits = number.length; length = start + digits; blocks = length + 9 > 64 ? Math.ceil((length + 9) / 64) : 1;
      bytes = new Uint8Array(blocks * 64);
      for (i = 0; i < start; i++) bytes[i] = said.charCodeAt(i);
      bytes[length] = 128;
      bytes[blocks * 64 - 2] = length * 8 >>> 8; bytes[blocks * 64 - 1] = length * 8 & 255;
    }
    for (i = 0; i < digits; i++) bytes[start + i] = number.charCodeAt(i);
    for (i = 0; i < 8; i++) h[i] = START[i];
    for (k = 0; k < blocks; k++) block(h, bytes, k * 64);
    if (h[0] >>> (32 - bits) === 0) return number;
  }
}

onmessage = function (e) { postMessage(find(e.data.stamp, e.data.bits)); };
