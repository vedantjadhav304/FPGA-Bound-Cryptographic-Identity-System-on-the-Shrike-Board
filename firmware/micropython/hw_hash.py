"""
FPGA Hardware Hash Accelerator — Hardware Fingerprinting
============================================
Uses the FPGA's hardware hash accelerator (manufacturing variation in LUT delays)
as the primary entropy source for hardware fingerprinting.

The FPGA implements 4 parallel 32-stage hardware hash accelerator instances.
Each challenge produces 4 HASH bits. 64 challenges → 256 HASH bits.

Architecture:
  RP2040 ──UART──► FPGA Hardware Hash Accelerator ──UART──► RP2040
  (challenges)     (LUT delay race)          (HASH bits)
                         │
                    SHA-256 Hash
                         │
                   256-bit Fingerprint

Modes:
  1. DEMO   — Single read, prints fingerprint
  2. ENROLL — Multiple reads, computes stability mask, saves to flash
  3. VERIFY — Reads fingerprint and compares against enrolled reference

Usage:
  import hw_hash
  hw_hash.demo()       # Quick single-read demo
  hw_hash.enroll(10)   # Enroll with 10 cycles
  hw_hash.verify()     # Verify current board
"""

from machine import UART, Pin, ADC, unique_id
import time
import json
import os
import struct
import hashlib

# ── HASH Configuration ─────────────────────────────────────────
HASH_SIZE             = 32         # bytes in final fingerprint (SHA-256)
ENROLL_FILE          = "hash_enrollment.json"
HAMMING_THRESHOLD    = 0.10       # 10% of stable bits — match threshold
NUM_CHALLENGES       = 64         # 64 challenges × 4 bits = 256 HASH bits

# UART to FPGA
FPGA_UART_ID         = 0
FPGA_UART_BAUD       = 115200
FPGA_UART_TX         = 0          # GP0 → FPGA RX
FPGA_UART_RX         = 1          # GP1 ← FPGA TX
FPGA_RST_PIN         = 2          # GP2 → FPGA rst (active HIGH)

# ── FPGA Reset ────────────────────────────────────────────────

def _init_fpga():
    """
    Ensure FPGA reset is deasserted (LOW = running).
    GP2 drives the FPGA's active-HIGH reset line.
    Must be called before any UART communication.
    """
    rst = Pin(FPGA_RST_PIN, Pin.OUT)
    rst.value(1)           # assert reset
    time.sleep(0.01)       # hold 10ms
    rst.value(0)           # release — FPGA starts running
    time.sleep(0.05)       # let FPGA initialize

# Initialize FPGA on module load
_init_fpga()

# ── Challenge Generation ──────────────────────────────────────

def _generate_challenges():
    """
    Generate deterministic challenge values for the hardware hash accelerator.
    Each challenge is 32 bits (4 bytes). We use a simple LFSR-like
    sequence to ensure good coverage of the MUX network paths.
    """
    challenges = []
    state = 0xDEADBEEF  # fixed seed — same challenges every time
    for _ in range(NUM_CHALLENGES):
        challenges.append(state & 0xFFFFFFFF)
        # Simple LFSR step (maximal-length 32-bit)
        bit = ((state >> 31) ^ (state >> 21) ^ (state >> 1) ^ state) & 1
        state = ((state << 1) | bit) & 0xFFFFFFFF
    return challenges


# ── FPGA Communication ────────────────────────────────────────

def _read_fpga_hash():
    """
    Read HASH response from the FPGA's hardware HASH.
    
    Protocol:
      TX to FPGA: [0x04] [ch0] [ch1] [ch2] [ch3]  (command + 32-bit challenge)
      RX from FPGA: [response_byte]                 (4 HASH bits in low nibble)
    
    Returns 32-byte (256-bit) HASH response from 64 challenges.
    """
    uart = UART(FPGA_UART_ID, baudrate=FPGA_UART_BAUD,
                tx=Pin(FPGA_UART_TX), rx=Pin(FPGA_UART_RX),
                timeout=500, timeout_char=50)
    
    # Flush any stale data
    while uart.any():
        uart.read()
    time.sleep(0.1)
    
    challenges = _generate_challenges()
    hash_bits = []  # collect 4-bit nibbles
    
    for ch in challenges:
        # Pack command + 4 challenge bytes as single packet
        ch_bytes = struct.pack('<I', ch)
        packet = bytes([0x04]) + ch_bytes
        uart.write(packet)
        
        # Wait for FPGA to process (8 rounds + UART TX ≈ 0.2ms)
        time.sleep(0.05)
        
        # Read response byte (4 HASH bits in low nibble)
        resp = uart.read(1)
        if resp and len(resp) > 0:
            hash_bits.append(resp[0] & 0x0F)
        else:
            hash_bits.append(0x00)
    
    uart.deinit()
    
    # Pack 64 nibbles (4-bit) into 32 bytes
    hash_raw = bytearray(32)
    for i in range(0, len(hash_bits), 2):
        if i + 1 < len(hash_bits):
            hash_raw[i // 2] = (hash_bits[i] & 0x0F) | ((hash_bits[i+1] & 0x0F) << 4)
        else:
            hash_raw[i // 2] = hash_bits[i] & 0x0F
    
    return hash_raw


def test_uart():
    """
    Diagnostic: Test UART communication with the FPGA.
    Sends BRAM read command (0x01) and checks if FPGA responds.
    Also tests HASH command (0x04) with a single challenge.
    """
    print("=" * 60)
    print("  UART Diagnostic Test")
    print("=" * 60)
    
    uart = UART(FPGA_UART_ID, baudrate=FPGA_UART_BAUD,
                tx=Pin(FPGA_UART_TX), rx=Pin(FPGA_UART_RX),
                timeout=1000, timeout_char=100)
    
    # Flush
    while uart.any():
        uart.read()
    time.sleep(0.1)
    
    # Test 1: BRAM read (command 0x01) — expects 258 bytes back
    print("\nTest 1: BRAM Read (cmd 0x01)")
    uart.write(bytes([0x01]))
    time.sleep(1.0)
    data = uart.read(258)
    if data and len(data) > 0:
        print("  ✓ Received {} bytes".format(len(data)))
        print("  First 8: {}".format(" ".join("{:02x}".format(b) for b in data[:8])))
        if len(data) >= 258:
            print("  Markers: 0x{:02x} 0x{:02x} (expect AA 55)".format(data[256], data[257]))
    else:
        print("  ✗ No response — UART TX/RX may not be connected!")
        print("  Check: RP2040 GP{} (TX) → FPGA rx".format(FPGA_UART_TX))
        print("  Check: RP2040 GP{} (RX) ← FPGA tx".format(FPGA_UART_RX))
    
    time.sleep(0.5)
    
    # Flush
    while uart.any():
        uart.read()
    time.sleep(0.1)
    
    # Test 2: HASH challenge (command 0x04)
    print("\nTest 2: HASH Challenge (cmd 0x04)")
    challenge = struct.pack('<I', 0xDEADBEEF)
    uart.write(bytes([0x04]) + challenge)
    time.sleep(0.5)
    resp = uart.read(1)
    if resp and len(resp) > 0:
        print("  ✓ Response: 0x{:02x} (HASH bits: {:04b})".format(resp[0], resp[0] & 0x0F))
    else:
        print("  ✗ No response to HASH challenge")
    
    uart.deinit()
    print("\n" + "=" * 60)


# ── Helper Functions ───────────────────────────────────────────

def _read_unique_id():
    """Read the RP2040 flash chip's factory-burned unique ID (8 bytes)."""
    return bytearray(unique_id())


def _read_hash():
    """
    Generate the hardware fingerprint.
    
    Primary source: FPGA hardware hash accelerator (manufacturing variation in LUT delays)
    Secondary source: RP2040 flash unique ID (factory-burned serial number)
    
    Both sources are combined and hashed with SHA-256 to produce
    a 256-bit fingerprint that requires BOTH chips.
    """
    # FPGA hardware hash accelerator — exploits manufacturing variation
    fpga_hash = _read_fpga_hash()       # 32 bytes from FPGA
    
    # RP2040 flash unique ID — factory-burned, per-chip unique
    uid = _read_unique_id()            # 8 bytes from RP2040
    
    # Combine both sources: FPGA HASH + flash UID
    combined = fpga_hash + uid
    
    # SHA-256 hash for uniform 256-bit fingerprint
    h = hashlib.sha256(combined)
    fingerprint = bytearray(h.digest())
    
    return fingerprint[:HASH_SIZE]


def _hamming_distance_bits(a, b, mask=None):
    """
    Compute Hamming distance in bits between two bytearrays.
    If mask is provided, only count bits where mask bit is 1.
    """
    dist = 0
    total = 0
    for i in range(min(len(a), len(b))):
        if mask is not None:
            xor = (a[i] ^ b[i]) & mask[i]
            total += bin(mask[i]).count('1')
        else:
            xor = a[i] ^ b[i]
            total += 8
        dist += bin(xor).count('1')
    return dist, total


def _bytes_to_hex_list(data):
    return ["{:02x}".format(b) for b in data]


def _hex_list_to_bytes(hex_list):
    return bytearray([int(h, 16) for h in hex_list])


def _save_enrollment(reference, mask, num_stable_bits):
    data = {
        "reference": _bytes_to_hex_list(reference),
        "mask": _bytes_to_hex_list(mask),
        "stable_bits": num_stable_bits,
        "hash_size": HASH_SIZE,
        "threshold": HAMMING_THRESHOLD
    }
    with open(ENROLL_FILE, 'w') as f:
        json.dump(data, f)
    print("Enrollment saved to", ENROLL_FILE)


def _load_enrollment():
    try:
        with open(ENROLL_FILE, 'r') as f:
            data = json.load(f)
        data["reference"] = _hex_list_to_bytes(data["reference"])
        data["mask"] = _hex_list_to_bytes(data["mask"])
        return data
    except OSError:
        print("ERROR: No enrollment file found. Run enroll() first.")
        return None


# ── Public API ─────────────────────────────────────────────────

def demo():
    """Single-read demo: collect fingerprint and display."""
    print("=" * 60)
    print("  FPGA Hardware Hash Accelerator — Demo Mode")
    print("=" * 60)

    # Show raw FPGA HASH data
    print("\nReading FPGA Hardware Hash Accelerator ({} challenges)...".format(NUM_CHALLENGES))
    fpga_raw = _read_fpga_hash()
    print("  FPGA HASH Raw ({} bytes):".format(len(fpga_raw)))
    for row in range(0, len(fpga_raw), 16):
        hex_str = " ".join("{:02x}".format(b) for b in fpga_raw[row:row+16])
        print("    {}".format(hex_str))

    # Show flash UID
    uid = _read_unique_id()
    print("\n  Flash Unique ID: ", uid.hex())

    # Combined fingerprint
    print("\nGenerating combined fingerprint...")
    combined = fpga_raw + uid
    h = hashlib.sha256(combined)
    hash = bytearray(h.digest())[:HASH_SIZE]

    print("\nHASH Fingerprint ({} bytes / {} bits):".format(len(hash), len(hash)*8))
    print("-" * 60)

    for row in range(0, len(hash), 16):
        addr = "{:04x}".format(row)
        hex_str = " ".join("{:02x}".format(b) for b in hash[row:row+16])
        ascii_str = "".join(chr(b) if 32 <= b < 127 else '.' for b in hash[row:row+16])
        print("{}  {}  |{}|".format(addr, hex_str, ascii_str))

    ones = sum(bin(b).count('1') for b in hash)
    total = len(hash) * 8
    print("-" * 60)
    print("Total bits: {}  |  1s: {} ({:.1f}%)  |  0s: {} ({:.1f}%)".format(
        total, ones, 100*ones/total, total-ones, 100*(total-ones)/total))
    print("=" * 60)
    return hash


def enroll(cycles=10):
    """Enrollment: read HASH over multiple cycles, identify stable bits."""
    print("=" * 60)
    print("  FPGA Hardware Hash Accelerator — Enrollment Mode")
    print("  Measurement cycles: {}".format(cycles))
    print("=" * 60)

    readings = []

    for i in range(cycles):
        print("\nCycle {}/{}:".format(i+1, cycles), end=" ")
        hash = _read_hash()
        readings.append(hash)
        preview = " ".join("{:02x}".format(b) for b in hash[:8])
        print("OK  [{}...]".format(preview))
        time.sleep(0.5)

    # Compute stability mask
    print("\nComputing stability mask...")
    reference = readings[0]
    mask = bytearray([0xFF] * HASH_SIZE)

    for reading in readings[1:]:
        for i in range(HASH_SIZE):
            flipped = reference[i] ^ reading[i]
            mask[i] &= ~flipped

    stable_bits = sum(bin(b).count('1') for b in mask)
    total_bits = HASH_SIZE * 8
    unstable_bits = total_bits - stable_bits

    print("\n" + "=" * 60)
    print("  Enrollment Results")
    print("=" * 60)
    print("  Total HASH bits:    {}".format(total_bits))
    print("  Stable bits:       {} ({:.1f}%)".format(stable_bits, 100*stable_bits/total_bits))
    print("  Unstable bits:     {} ({:.1f}%)".format(unstable_bits, 100*unstable_bits/total_bits))
    print("  Match threshold:   {:.0f}% Hamming distance".format(HAMMING_THRESHOLD * 100))
    print("  Max flips allowed: {} bits".format(int(stable_bits * HAMMING_THRESHOLD)))
    print("=" * 60)

    _save_enrollment(reference, mask, stable_bits)

    # Stability heatmap
    print("\nStability heatmap (each char = 1 byte = 8 bits):")
    print("  (█=all stable, ░=some unstable, ·=all unstable)")
    line = ""
    for i in range(HASH_SIZE):
        sb = bin(mask[i]).count('1')
        if sb == 8:
            line += "█"
        elif sb > 0:
            line += "░"
        else:
            line += "·"
        if (i + 1) % 64 == 0:
            print("  " + line)
            line = ""
    if line:
        print("  " + line)

    return reference, mask


def verify():
    """Verification: read HASH and compare against enrolled reference."""
    print("=" * 60)
    print("  FPGA Hardware Hash Accelerator — Verification Mode")
    print("=" * 60)

    enrollment = _load_enrollment()
    if enrollment is None:
        return None

    reference = enrollment["reference"]
    mask = enrollment["mask"]
    stable_bits = enrollment["stable_bits"]
    threshold = enrollment["threshold"]

    print("Reading fingerprint...")
    hash = _read_hash()

    distance, compared = _hamming_distance_bits(hash, reference, mask)

    if compared == 0:
        print("ERROR: No stable bits — enrollment may be corrupted")
        return None

    pct = distance / compared
    max_allowed = int(compared * threshold)

    print("\n" + "=" * 60)
    print("  Verification Results")
    print("=" * 60)
    print("  Stable bits compared: {}".format(compared))
    print("  Bits different:       {} ({:.2f}%)".format(distance, 100*pct))
    print("  Threshold:            {} ({:.0f}%)".format(max_allowed, threshold*100))
    print()

    if distance <= max_allowed:
        print("  ╔══════════════════════════════════╗")
        print("  ║    ✓  MATCH — Board Verified!    ║")
        print("  ╚══════════════════════════════════╝")
        result = True
    else:
        print("  ╔══════════════════════════════════╗")
        print("  ║    ✗  MISMATCH — Different Board ║")
        print("  ╚══════════════════════════════════╝")
        result = False

    print("=" * 60)
    return result


def compare_boards():
    """Compare current board against enrolled reference from another board."""
    print("=" * 60)
    print("  FPGA Hardware Hash Accelerator — Cross-Board Comparison")
    print("=" * 60)

    enrollment = _load_enrollment()
    if enrollment is None:
        print("Enroll Board 1 first, then switch to Board 2 and run compare_boards()")
        return None

    reference = enrollment["reference"]

    print("Reading fingerprint from CURRENT board...")
    hash = _read_hash()

    dist_raw, total_raw = _hamming_distance_bits(hash, reference)

    mask = enrollment["mask"]
    dist_masked, total_masked = _hamming_distance_bits(hash, reference, mask)

    print("\n" + "=" * 60)
    print("  Cross-Board Comparison Results")
    print("=" * 60)
    print("  Raw comparison (all {} bits):".format(total_raw))
    print("    Bits different: {} ({:.1f}%)".format(dist_raw, 100*dist_raw/total_raw))
    print()
    print("  Stable-only comparison ({} bits):".format(total_masked))
    if total_masked > 0:
        print("    Bits different: {} ({:.1f}%)".format(dist_masked, 100*dist_masked/total_masked))
    print()

    if total_raw > 0 and (dist_raw / total_raw) > 0.30:
        print("  → Boards have DIFFERENT fingerprints (good uniqueness!)")
    elif total_raw > 0:
        print("  → Boards have SIMILAR fingerprints (may be same board)")
    print("=" * 60)


def raw_read():
    """Simple single read, returns raw fingerprint bytearray."""
    return _read_hash()


def show_sources():
    """Show all raw entropy sources individually (for debugging)."""
    print("=" * 60)
    print("  Raw Entropy Sources")
    print("=" * 60)

    uid = _read_unique_id()
    print("\n  Flash Unique ID ({} bytes):".format(len(uid)))
    print("    ", uid.hex())

    print("\n  Reading FPGA Hardware Hash Accelerator...")
    fpga = _read_fpga_hash()
    print("  FPGA HASH Response ({} bytes):".format(len(fpga)))
    for row in range(0, len(fpga), 16):
        hex_str = " ".join("{:02x}".format(b) for b in fpga[row:row+16])
        print("    {}".format(hex_str))

    ones = sum(bin(b).count('1') for b in fpga)
    total = len(fpga) * 8
    print("  FPGA HASH bit distribution: 1s={} ({:.1f}%), 0s={} ({:.1f}%)".format(
        ones, 100*ones/total, total-ones, 100*(total-ones)/total))

    print("=" * 60)


# ── Main Entry ────────────────────────────────────────────────
if __name__ == "__main__":
    print()
    print("FPGA Hardware Hash Accelerator Module Loaded")
    print("  test_uart()      — Test UART link to FPGA")
    print("  demo()           — Single read, show fingerprint")
    print("  show_sources()   — Show raw entropy sources")
    print("  enroll(10)       — Enroll with 10 cycles")
    print("  verify()         — Verify board against enrollment")
    print("  compare_boards() — Compare two different boards")
    print("  raw_read()       — Return raw HASH bytearray")
    print()
