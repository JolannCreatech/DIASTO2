import { describe, expect, it } from "vitest";

import PcmRingBuffer from "../src/audio/ring-buffer";

describe("PcmRingBuffer", () => {
  it("writes and reads the same samples", () => {
    const buf = new PcmRingBuffer(100, 2);
    const samples = new Float32Array([0.1, 0.2, 0.3, 0.4]); // 2 frames
    const written = buf.write(samples);
    expect(written).toBe(2);
    expect(buf.available).toBe(2);
    expect(buf.free).toBe(98);

    const result = buf.read(2);
    expect(result.underrun).toBe(false);
    expect(result.samples).toHaveLength(4);
    expect(result.samples[0]).toBeCloseTo(0.1, 6);
    expect(result.samples[1]).toBeCloseTo(0.2, 6);
    expect(result.samples[2]).toBeCloseTo(0.3, 6);
    expect(result.samples[3]).toBeCloseTo(0.4, 6);
    expect(buf.available).toBe(0);
  });

  it("wraps around the buffer", () => {
    const buf = new PcmRingBuffer(4, 2);
    // Write 3 frames (buffer capacity is 4)
    const w1 = buf.write(new Float32Array([1, 2, 3, 4, 5, 6])); // 3 frames
    expect(w1).toBe(3);
    expect(buf.available).toBe(3);

    // Read 2 frames
    const r1 = buf.read(2);
    expect(r1.underrun).toBe(false);
    expect(buf.available).toBe(1);

    // Write 3 more frames (1 existing + 3 new = 4, capacity is 4)
    const w2 = buf.write(new Float32Array([7, 8, 9, 10, 11, 12])); // 3 frames
    expect(w2).toBe(3);
    expect(buf.available).toBe(4);
    expect(buf.fillFraction).toBe(1.0);

    // Write more - should be dropped (buffer full)
    const w3 = buf.write(new Float32Array([13, 14])); // 1 frame
    expect(w3).toBe(0);
    expect(buf.available).toBe(4);

    // Read all 4 frames
    const r2 = buf.read(4);
    expect(r2.underrun).toBe(false);
    expect(r2.samples).toHaveLength(8);
    // Frame 3 (index 2): [5, 6], then frames 4-6: [7,8], [9,10], [11,12]
    expect(r2.samples[0]).toBeCloseTo(5, 6);
    expect(r2.samples[1]).toBeCloseTo(6, 6);
    expect(r2.samples[2]).toBeCloseTo(7, 6);
    expect(r2.samples[3]).toBeCloseTo(8, 6);
    expect(r2.samples[4]).toBeCloseTo(9, 6);
    expect(r2.samples[5]).toBeCloseTo(10, 6);
    expect(r2.samples[6]).toBeCloseTo(11, 6);
    expect(r2.samples[7]).toBeCloseTo(12, 6);
  });

  it("returns silence on underrun", () => {
    const buf = new PcmRingBuffer(100, 2);
    const result = buf.read(5);
    expect(result.underrun).toBe(true);
    expect(result.samples).toHaveLength(10);
    expect(result.samples.every((v) => v === 0)).toBe(true);
  });

  it("reads partial when buffer has fewer frames", () => {
    const buf = new PcmRingBuffer(100, 2);
    buf.write(new Float32Array([1, 2, 3, 4])); // 2 frames
    const result = buf.read(5);
    expect(result.underrun).toBe(true);
    expect(result.samples).toHaveLength(10);
    expect(result.samples[0]).toBeCloseTo(1, 6);
    expect(result.samples[1]).toBeCloseTo(2, 6);
    expect(result.samples[2]).toBeCloseTo(3, 6);
    expect(result.samples[3]).toBeCloseTo(4, 6);
    expect(result.samples[4]).toBe(0);
    expect(result.samples[5]).toBe(0);
    expect(result.samples[6]).toBe(0);
    expect(result.samples[7]).toBe(0);
    expect(result.samples[8]).toBe(0);
    expect(result.samples[9]).toBe(0);
  });

  it("tracks fill fraction correctly", () => {
    const buf = new PcmRingBuffer(100, 2);
    expect(buf.fillFraction).toBe(0);
    expect(buf.availableSeconds).toBe(0);

    buf.write(new Float32Array(new ArrayBuffer(400))); // 50 frames (400 bytes / 4 bytes per element / 2 channels = 50)
    expect(buf.available).toBe(50);
    expect(buf.fillFraction).toBe(0.5);
    expect(buf.availableSeconds).toBeCloseTo(50 / 48000, 6);

    buf.clear();
    expect(buf.available).toBe(0);
    expect(buf.fillFraction).toBe(0);
  });

  it("handles mono channel", () => {
    const buf = new PcmRingBuffer(100, 1);
    const samples = new Float32Array([0.1, 0.2, 0.3]);
    const written = buf.write(samples);
    expect(written).toBe(3);
    expect(buf.available).toBe(3);

    const result = buf.read(3);
    expect(result.underrun).toBe(false);
    expect(result.samples).toHaveLength(3);
    expect(result.samples[0]).toBeCloseTo(0.1, 6);
    expect(result.samples[1]).toBeCloseTo(0.2, 6);
    expect(result.samples[2]).toBeCloseTo(0.3, 6);
  });
});