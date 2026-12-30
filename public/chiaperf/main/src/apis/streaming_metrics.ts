// Shared streaming throughput and MTP acceptance-rate metrics for APIs that
// measure streamed output via measureStreamingRun().

import type { StreamingRunResult } from '../runner.js';

// Drafter lookahead for speculative decoding (MTP): the number of tokens the
// drafter proposes per verification step. Must match Chrome's drafter config.
export const MTP_GAMMA = 4;

interface ComputeStreamingMetricsOptions<
  TChunk extends LanguageModelStreamChunk,
> {
  streamRes: StreamingRunResult<TChunk>;
  tokens: number;
  recordAcceptanceRate?: boolean;
  countFirstChunkTokens: (chunk: TChunk) => Promise<number>;
}

export interface StreamingMetrics {
  timeToFirstTokenMs: number;
  totalTimeMs: number;
  decodeTokens: number;
  decodeDurationSec: number;
  chunkCount: number;
  tokensPerSecond: number;
  acceptanceRate: number;
  responseText: string;
}

export async function computeStreamingMetrics<
  TChunk extends LanguageModelStreamChunk,
>({
  streamRes,
  tokens,
  recordAcceptanceRate,
  countFirstChunkTokens,
}: ComputeStreamingMetricsOptions<TChunk>): Promise<StreamingMetrics> {
  // Speculative decoding (MTP) acceptance rate.
  // Accounts for partial final chunk cut off by EOS using expected value:
  // A = (tokens - chunkCount) / (chunkCount - 0.5)
  // Emitted to window.metrics only for MTP stories to avoid noise and dead
  // series on non-MTP stories.
  const acceptanceRate = streamRes.chunkCount > 0 ?
    ((tokens - streamRes.chunkCount) / (streamRes.chunkCount - 0.5)) /
      MTP_GAMMA :
    0;

  const firstChunkTokens = recordAcceptanceRate ?
    1 + acceptanceRate * MTP_GAMMA :
    await countFirstChunkTokens(streamRes.firstChunk);
  // Exclude the first chunk's tokens to measure decode rate after the first
  // chunk arrives.
  const decodeTokens = Math.max(0, tokens - firstChunkTokens);
  const tokensPerSecond = streamRes.durationSec > 0 ?
    decodeTokens / streamRes.durationSec :
    0;

  return {
    timeToFirstTokenMs: streamRes.timeToFirstTokenMs,
    totalTimeMs: streamRes.totalTimeMs,
    decodeTokens,
    decodeDurationSec: streamRes.durationSec,
    chunkCount: streamRes.chunkCount,
    tokensPerSecond,
    acceptanceRate,
    responseText: streamRes.responseText,
  };
}
