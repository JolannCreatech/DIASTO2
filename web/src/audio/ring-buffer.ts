/**
 * Client-side PCM ring buffer for decoupling network arrival from audio playback.
 *
 * The WebSocket/HTTP stream delivers PCM chunks at irregular intervals due to
 * network jitter, server generation variance, and browser scheduling.  Without
 * a buffer, every network hiccup becomes an audible gap.
 *
 * This ring buffer holds decoded Float32 stereo PCM samples (interleaved).
 * The network/receive thread deposits samples via ``write``; the audio
 * scheduling thread consumes them via ``read`` at a constant rate driven by
 * the AudioContext clock.  The two are fully decoupled.
 *
 * Because JavaScript is single-threaded for synchronous code, no locking is
 * needed: ``write`` and ``read`` run to completion without interruption.
 */

export class PcmRingBuffer {
  private readonly _data: Float32Array;
  private readonly _capacityFrames: number;
  private readonly _channels: number;
  private _read = 0;
  private _write = 0;
  private _size = 0;

  constructor(capacityFrames: number, channels: number = 2) {
    this._capacityFrames = Math.max(1, capacityFrames);
    this._channels = Math.max(1, channels);
    this._data = new Float32Array(this._capacityFrames * this._channels);
  }

  /** Total capacity in stereo frames. */
  get capacityFrames(): number {
    return this._capacityFrames;
  }

  /** Number of channels. */
  get channels(): number {
    return this._channels;
  }

  /** Number of complete stereo frames available for reading. */
  get available(): number {
    return this._size;
  }

  /** Number of stereo frames free for writing. */
  get free(): number {
    return this._capacityFrames - this._size;
  }

  /** Fill fraction (0.0 empty to 1.0 full). */
  get fillFraction(): number {
    return this._size / this._capacityFrames;
  }

  /** Duration of available audio in seconds (assuming 48 kHz). */
  get availableSeconds(): number {
    return this._size / 48000.0;
  }

  /** Duration of free space in seconds (assuming 48 kHz). */
  get freeSeconds(): number {
    return this.free / 48000.0;
  }

  /**
   * Write interleaved stereo PCM samples into the buffer.
   * Returns the number of frames actually written (may be less than requested
   * if the buffer is full).
   */
  write(samples: Float32Array): number {
    const frames = Math.floor(samples.length / this._channels);
    if (frames <= 0) return 0;

    const writable = Math.min(frames, this.free);
    if (writable <= 0) return 0;

    const contiguous = this._capacityFrames - this._write;
    const first = Math.min(writable, contiguous);
    const firstSamples = first * this._channels;
    const dstOffset = this._write * this._channels;

    // First segment (may be at end of buffer)
    this._data.set(samples.subarray(0, firstSamples), dstOffset);

    const remaining = writable - first;
    if (remaining > 0) {
      // Wrap around to beginning
      const remainingSamples = remaining * this._channels;
      this._data.set(samples.subarray(firstSamples, firstSamples + remainingSamples), 0);
    }

    this._write = (this._write + writable) % this._capacityFrames;
    this._size += writable;
    return writable;
  }

  /**
   * Read up to ``frames`` stereo frames from the buffer.
   * Returns a new Float32Array with interleaved stereo samples.  If fewer
   * frames are available, the remainder is zero-filled (silence).
   */
  read(frames: number): { samples: Float32Array; underrun: boolean } {
    frames = Math.max(0, frames);
    const out = new Float32Array(frames * this._channels).fill(0.0);

    const readable = Math.min(frames, this._size);
    if (readable > 0) {
      const contiguous = this._capacityFrames - this._read;
      const first = Math.min(readable, contiguous);
      const firstSamples = first * this._channels;
      const srcOffset = this._read * this._channels;

      // First segment (may be at end of buffer)
      out.set(this._data.subarray(srcOffset, srcOffset + firstSamples), 0);

      const remaining = readable - first;
      if (remaining > 0) {
        const remainingSamples = remaining * this._channels;
        out.set(this._data.subarray(0, remainingSamples), firstSamples);
      }

      this._read = (this._read + readable) % this._capacityFrames;
      this._size -= readable;
    }

    const underrun = readable < frames;
    return { samples: out, underrun };
  }

  /** Clear the buffer, discarding all buffered audio. */
  clear(): void {
    this._read = 0;
    this._write = 0;
    this._size = 0;
    this._data.fill(0.0);
  }
}

export default PcmRingBuffer;