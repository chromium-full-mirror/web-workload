// Augmentations on top of `@types/dom-chromium-ai` for experimental Canary
// features not yet in DefinitelyTyped:
// 1. Open-loop tool calling on `LanguageModel` (crbug.com/570714809).
// 2. The Decisions API (`DecisionModel`, crbug.com/581880634).
// 3. Benchmark runner globals on `window`.

// --- LanguageModel open-loop tool calling extensions ---

interface LanguageModelOpenLoopTool {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  execute?: LanguageModelToolFunction;
}

interface LanguageModelToolCallValue {
  callId?: string;
  callID?: string;
  name?: string;
  arguments?: unknown;
}

type LanguageModelStreamChunk =
  | string
  | { type: 'text'; value: string }
  | { type: 'tool-call'; value?: LanguageModelToolCallValue };

// Built-in `Omit` collapses union types; distribute over unions to preserve
// `LanguageModelSamplingOptions`'s mutual exclusion of `samplingMode` vs
// `topK`/`temperature`.
type DistributiveOmit<T, K extends PropertyKey> = T extends unknown
  ? Omit<T, K>
  : never;

type LanguageModelExtendedCreateOptions = DistributiveOmit<
  LanguageModelCreateOptions,
  'expectedOutputs' | 'tools'
> & {
  expectedOutputs?: (LanguageModelExpected | { type: 'tool-call' })[];
  tools?: (LanguageModelTool | LanguageModelOpenLoopTool)[];
};

type LanguageModelExtendedPrompt =
  | LanguageModelPrompt
  | {
      role: 'system' | 'user' | 'assistant';
      content: (
        | LanguageModelMessageContent
        | { type: 'tool-call'; value?: LanguageModelToolCallValue }
      )[];
    }[];

interface LanguageModel {
  promptStreaming(
    input: LanguageModelExtendedPrompt,
    options?: LanguageModelPromptOptions
  ): ReadableStream<LanguageModelStreamChunk>;
  measureContextUsage(
    input: LanguageModelExtendedPrompt,
    options?: LanguageModelPromptOptions
  ): Promise<number>;
}

// --- DecisionModel (Decisions API) ---

interface DecisionModelOption {
  label: string;
  description?: string;
}

type DecisionModelQuestion =
  | {
      id: string;
      type: 'boolean';
      prompt: string;
    }
  | {
      id: string;
      type: 'choice';
      prompt: string;
      options: readonly DecisionModelOption[];
    }
  | {
      id: string;
      type: 'score';
      prompt: string;
      options?: readonly DecisionModelOption[];
    };

interface DecisionModelCreateCoreOptions {
  expectedInputs?: readonly LanguageModelExpected[];
  questions: readonly DecisionModelQuestion[];
}

interface DecisionModelCreateOptions extends DecisionModelCreateCoreOptions {
  signal?: AbortSignal;
  monitor?: CreateMonitorCallback;
}

interface DecisionModelDecideOptions {
  signal?: AbortSignal;
}

interface DecisionOutput {
  label: string;
  confidence: number;
  score?: number;
  expectedScore?: number;
}

type DecisionModelResult = Record<string, DecisionOutput>;

declare abstract class DecisionModel implements DestroyableModel {
  static availability(
    options?: DecisionModelCreateCoreOptions
  ): Promise<Availability>;
  static create(options: DecisionModelCreateOptions): Promise<DecisionModel>;

  decide(
    input: string,
    options?: DecisionModelDecideOptions
  ): Promise<DecisionModelResult>;
  destroy(): void;
}

// --- Benchmark globals ---

type TestStatus = 'waiting' | 'running' | 'success' | 'failed';
type MetricValue = number | number[] | undefined;
type FlattenedMetrics = Record<string, MetricValue>;

interface Window {
  testStatus?: TestStatus;
  metrics?: FlattenedMetrics;
}
