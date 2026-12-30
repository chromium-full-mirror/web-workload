export interface Summary {
  value: string;
  label: string;
}

export interface Story<
  TOptions extends object = object,
  TMetrics extends object = object,
> {
  readonly name: string;
  readonly createOptions: TOptions;
  run(): Promise<TMetrics>;
}

export interface ApiConfig<
  TOptions extends object = object,
  TMetrics extends object = object,
  TStory extends Story<TOptions, TMetrics> = Story<TOptions, TMetrics>,
> {
  readonly name: string;
  readonly label: string;
  readonly needsOffload: boolean;
  readonly defaultStories: readonly string[];
  readonly stories: Readonly<Record<string, TStory>>;
  isSupported(): boolean;
  availability(options: TOptions): Promise<Availability>;
  createSession(
    options: TOptions & { monitor?: CreateMonitorCallback }
  ): Promise<DestroyableModel>;
  createStoryCard(story: TStory, storyMetrics: TMetrics): Node;
  summarize(results: Record<string, TMetrics>): Summary;
}

export interface StreamingRunResult<TChunk extends LanguageModelStreamChunk> {
  timeToFirstTokenMs: number;
  totalTimeMs: number;
  durationSec: number;
  chunkCount: number;
  firstChunk: TChunk;
  responseText: string;
}

interface ColdAndWarmOptions<
  TSession extends DestroyableModel,
  TResult extends { responseText: string },
> {
  storyName: string;
  createSession: () => Promise<TSession>;
  runIteration: (session: TSession, isCold: boolean) => Promise<TResult>;
}

interface ColdAndWarmResult<TResult> {
  sessionCreationTimeMs: number;
  warmSessionCreationTimeMs: number[];
  coldResult: TResult;
  warmResults: TResult[];
}

const gaugeFill = document.getElementById('gauge-fill');
const gaugeValue = document.getElementById('gauge-value');
const gaugeLabel = document.getElementById('gauge-label');
const statusText = document.getElementById('status-text');
const statusSpinner = document.getElementById('status-spinner');

const R = 100;
const CIRCUMFERENCE = 2 * Math.PI * R;

const WARM_RUNS = 5;

export function setProgress(percent: number): void {
  const offset = CIRCUMFERENCE - (percent / 100) * CIRCUMFERENCE;
  if (gaugeFill) gaugeFill.style.strokeDashoffset = String(offset);
}

export function updateUI(
  state: TestStatus,
  message: string,
  val: string,
  label: string
): void {
  if (statusText) {
    statusText.className = 'status-text ' + state;
    statusText.textContent = message;
  }
  if (gaugeValue) gaugeValue.textContent = val;
  if (gaugeLabel) gaugeLabel.textContent = label;
  if (statusSpinner) {
    statusSpinner.style.display = state === 'running' ? 'block' : 'none';
  }
}

export function average(arr: readonly number[]): number {
  if (!arr || arr.length === 0) return 0;
  return arr.reduce((a, b) => a + b, 0) / arr.length;
}

export async function measureStreamingRun<
  TChunk extends LanguageModelStreamChunk,
>(startStream: () => AsyncIterable<TChunk>): Promise<StreamingRunResult<TChunk>> {
  const startTime = performance.now();
  const stream = startStream();
  let firstChunk!: TChunk;
  let firstChunkTime: number | undefined;
  let timeToFirstTokenMs = 0;
  let responseText = '';
  let chunkCount = 0;

  for await (const chunk of stream) {
    // Writing Assistance APIs (e.g. AISummarizer) emit a final empty string
    // chunk on the is_complete callback; skip it so chunkCount, firstChunk,
    // and MTP acceptanceRate are not skewed.
    if (chunk === '') continue;
    chunkCount++;
    if (firstChunkTime === undefined) {
      firstChunk = chunk;
      firstChunkTime = performance.now();
      timeToFirstTokenMs = firstChunkTime - startTime;
    }
    if (typeof chunk === 'string') {
      responseText += chunk;
    } else if (chunk && chunk.type === 'tool-call' && chunk.value) {
      responseText += JSON.stringify({
        type: chunk.type,
        value: {
          callId: chunk.value.callId ?? chunk.value.callID,
          name: chunk.value.name,
          arguments: chunk.value.arguments,
        },
      });
    } else if (chunk && chunk.type === 'text') {
      responseText += chunk.value;
    } else {
      responseText += JSON.stringify(chunk);
    }
  }

  if (firstChunkTime === undefined) {
    throw new Error('Streaming run completed without emitting any chunks.');
  }
  const endTime = performance.now();
  const totalTimeMs = endTime - startTime;
  const durationSec = (endTime - firstChunkTime) / 1000;

  return {
    timeToFirstTokenMs,
    totalTimeMs,
    durationSec,
    chunkCount,
    firstChunk,
    responseText,
  };
}

// Sleep 12s (exceeding Chrome's 10s idle timeout) so the on-device model is
// offloaded before the next cold measurement.
export async function offloadModel(): Promise<void> {
  console.log('Sleeping 12s to allow model offloading...');
  updateUI('running', 'Waiting for model offload (12s)...', '--', 'Waiting');
  await new Promise(resolve => setTimeout(resolve, 12000));
}

export async function runColdAndWarm<
  TSession extends DestroyableModel,
  TResult extends { responseText: string },
>({
  storyName,
  createSession,
  runIteration,
}: ColdAndWarmOptions<TSession, TResult>): Promise<ColdAndWarmResult<TResult>> {
  const startCreate = performance.now();
  const session = await createSession();
  const endCreate = performance.now();
  setProgress(100);

  const sessionCreationTimeMs = endCreate - startCreate;
  let coldResult: TResult;
  try {
    updateUI('running', 'Executing cold prompt...', '--', 'Running');
    coldResult = await runIteration(session, /* isCold= */ true);
    console.log(
      `[Cold Run Output for ${storyName}]: ${coldResult.responseText}`);
  } finally {
    session.destroy();
  }

  const warmSessionCreationTimeMs: number[] = [];
  const warmResults: TResult[] = [];
  for (let i = 0; i < WARM_RUNS; i++) {
    updateUI(
      'running', `Executing warm prompt ${i + 1}/${WARM_RUNS}...`, '--',
      'Running');
    const warmStartCreate = performance.now();
    const warmSession = await createSession();
    warmSessionCreationTimeMs.push(performance.now() - warmStartCreate);
    try {
      const warmRes = await runIteration(warmSession, /* isCold= */ false);
      warmResults.push(warmRes);
      console.log(
        `[Warm Run ${i + 1} Output for ${storyName}]: ` +
        `${warmRes.responseText}`);
    } finally {
      warmSession.destroy();
    }
  }

  return {
    sessionCreationTimeMs,
    warmSessionCreationTimeMs,
    coldResult,
    warmResults,
  };
}
