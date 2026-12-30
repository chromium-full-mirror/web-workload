// Benchmark stories for the Summarizer API (`Summarizer`).
// Spec: https://github.com/WICG/writing-assistance-apis
//
// Default stories (`tldr_short`, `key_points_medium`, `headline_short`,
// `long_article_tldr`) use English `'plain-text'` options with no `context` or
// `sharedContext` so they run cleanly across all `preference` values, including
// `preference=speed` (which restricts language, type, context, and input
// quota). Opt-in stories cover `type: 'teaser'` with `sharedContext` + per-call
// `context` (`teaser_context`) and Multi-Token Prediction / speculative
// decoding (`mtp_tldr`, `mtp_key_points`).
//
// The `preference` URL parameter selects Chrome's performance preference:
// `auto` (default), `speed`, or `capability`.

import {
  type ApiConfig,
  type Story,
  type Summary,
  average,
  measureStreamingRun,
  runColdAndWarm,
} from '../runner.js';
import {
  type StreamingMetrics,
  computeStreamingMetrics,
} from './streaming_metrics.js';

interface SummarizerStoryDef {
  name: string;
  createOptions: SummarizerCreateOptions;
  input: string;
  summarizeOptions?: SummarizerSummarizeOptions;
  recordAcceptanceRate?: boolean;
}

interface SummarizerStoryMetrics {
  sessionCreationTimeMs: number;
  warmSessionCreationTimeMs: number[];
  coldTimeToFirstTokenMs: number;
  coldTotalPromptTimeMs: number;
  coldTokensPerSecond: number;
  warmTimeToFirstTokenMs: number[];
  warmTotalPromptTimeMs: number[];
  warmTokensPerSecond: number[];
  coldAcceptanceRate?: number;
  warmAcceptanceRate?: number[];
  [metricKey: string]: MetricValue;
}

type SummarizerStory = Story<SummarizerCreateOptions, SummarizerStoryMetrics>;

const VALID_PREFERENCES: readonly PerformancePreference[] = Object.freeze([
  'auto',
  'speed',
  'capability',
]);

const BASE_CREATE_OPTIONS = Object.freeze<SummarizerCreateCoreOptions>({
  format: 'plain-text',
  expectedInputLanguages: Object.freeze(['en']),
  outputLanguage: 'en',
});

const DEFAULT_SUMMARIZE_OPTIONS = Object.freeze<SummarizerSummarizeOptions>({});

// Medium-length article (~260 words) used for TL;DR, headline, teaser, and MTP
// stories.
const GRID_STORAGE_ARTICLE =
  'Regional utility operators have completed a twelve-month field evaluation ' +
  'of modular iron-air battery installations paired with existing solar and ' +
  'wind substations across three coastal counties. Unlike conventional ' +
  'lithium-ion banks designed for two- to four-hour evening peaks, the pilot ' +
  'arrays were engineered to discharge continuously for up to one hundred ' +
  'hours during extended cloud cover or calm winter fronts.\n\n' +
  'Each enclosure houses stacked iron electrodes submerged in a water-based ' +
  'potassium hydroxide electrolyte. During discharge, the iron oxidizes into ' +
  'rust while releasing electrical current to the distribution feeder; ' +
  'during off-peak charging, surplus renewable electricity reverses the ' +
  'chemical reaction and restores metallic iron. Because the active ' +
  'materials are abundant and non-flammable, sites did not require the ' +
  'vapor-suppression vaults or wide thermal setbacks mandated for ' +
  'high-density lithium yards.\n\n' +
  'Across the trial year, the three installations delivered 94 percent ' +
  'scheduled availability and absorbed more than 18 gigawatt-hours of wind ' +
  'generation that would otherwise have been curtailed overnight. Operators ' +
  'reported that round-trip electrical efficiency averaged 42 percent—far ' +
  'below the 85 percent typical of lithium-ion packs—meaning the technology ' +
  'is poorly suited for frequent intraday arbitrage. However, when paired ' +
  'with smaller lithium inverters that handle minute-to-minute frequency ' +
  'regulation, the hybrid substations cut diesel peaker runtime by 61 ' +
  'percent during two multi-day autumn storms.\n\n' +
  'Engineers identified electrolyte water top-ups, pump seal wear, and ' +
  'colder-weather voltage droop as the main maintenance priorities before ' +
  'scaling. Even with those adjustments, project economists estimated that ' +
  'capital costs per kilowatt-hour of multi-day storage fell roughly one-' +
  'tenth of lithium equivalents, prompting two neighboring grid authorities ' +
  'to open competitive bids for 50-megawatt commercial deployments starting ' +
  'next spring.';

// Structured engineering update (~320 words) with distinct factual points for
// key-points extraction stories.
const RELEASE_REPORT_TEXT =
  'Quarterly Platform Engineering Review — Q3 Infrastructure Summary\n\n' +
  '1. Build Pipeline & Caching: The distributed compilation cluster migrated ' +
  'from spinning-disk caches to NVMe-backed regional shards in July. Median ' +
  'incremental C++ link times dropped from 4 minutes 18 seconds to 1 minute ' +
  '52 seconds across 14,000 daily CI jobs, while remote cache hit rates ' +
  'climbed from 78 percent to 93.4 percent. Two brief cache-eviction storms ' +
  'occurred after a dependency graph restructure and were resolved by ' +
  'pinning toolchain digests per release branch.\n\n' +
  '2. Telemetry Ingestion & Storage: Log pipelines processed an average of ' +
  '4.2 million events per second, up 27 percent from Q2 following the launch ' +
  'of mobile crash symbolication. Switching cold archive partitions from ' +
  'gzip to Zstandard level 6 reduced monthly object-storage footprint by 31 ' +
  'percent without raising query decompression latency above the 250-' +
  'millisecond p95 target. One schema migration momentarily dropped custom ' +
  'histogram tags for 18 minutes before automated canary rollback ' +
  'engaged.\n\n' +
  '3. Edge Proxy & TLS Upgrades: All 42 edge points of presence completed ' +
  'rollout of HTTP/3 connection coalescing and post-quantum hybrid key ' +
  'exchange (X25519MLKEM768). Median mobile handshake latency improved by 19 ' +
  'milliseconds on high-loss cellular links, with no measurable rise in CPU ' +
  'utilization on proxy frontends. Legacy enterprise middleboxes accounted ' +
  'for 0.04 percent fallback to TLS 1.2, well within the expected ' +
  'threshold.\n\n' +
  '4. Database Reliability: Primary metadata clusters executed four planned ' +
  'regional failovers during peak traffic windows. Every failover completed ' +
  'within 11 seconds with zero committed write loss, validating the new ' +
  'quorum lease timer. Read-replica lag still spikes briefly during nightly ' +
  'compaction jobs; scheduling compaction across staggered two-hour windows ' +
  'is planned for early Q4.\n\n' +
  '5. Cost & Capacity Outlook: Overall compute spend remained 6 percent ' +
  'below forecast thanks to ARM64 worker adoption reaching 64 percent of ' +
  'stateless microservices. Priorities for Q4 include retiring the remaining ' +
  'x86 batch pools, automating synthetic load tests before major schema ' +
  'rollouts, and expanding NVMe cache replication to the Tokyo and Frankfurt ' +
  'build regions.';

// Long multi-section article (~1,120 words, ~1,500 tokens) to benchmark
// long-input prefill latency while remaining safely under Chrome's 8k
// speed-preference context limit (including the ~400-token prompt template).
const LONG_TRANSIT_ARTICLE =
  'Electrifying Metropolitan Bus Fleets: Lessons from Five Years of Full-' +
  'Corridor Deployments\n\n' +
  'Over the past five years, municipal transit agencies across North ' +
  'America, Europe, and East Asia have moved from small five-bus ' +
  'zero-emission ' +
  'demonstrations to operating entire depots of battery-electric buses on ' +
  'high-frequency arterial corridors. Early pilots focused almost ' +
  'exclusively on tailpipe emissions and passenger ride quality, often ' +
  'treating charging infrastructure as a minor facility upgrade. Full-scale ' +
  'rollouts have shown that fleet electrification is fundamentally a ' +
  'systems engineering problem spanning utility interconnection, depot ' +
  'geometry, thermal physics, route scheduling software, and workshop ' +
  'training.\n\n' +
  'Depot Power Architecture and Grid Coordination\n' +
  'A single forty-foot transit bus typically carries between 400 and 550 ' +
  'kilowatt-hours of lithium iron phosphate or nickel-manganese-cobalt ' +
  'battery capacity. Charging a yard of 120 buses overnight within a five-' +
  'hour off-peak window requires roughly 8 to 12 megawatts of sustained ' +
  'power—comparable to a regional hospital or mid-sized data center. In ' +
  'several older cities, the nearest distribution feeder lacked headroom for ' +
  'even half that load, forcing agencies to wait eighteen to thirty-six ' +
  'months for utility substation transformer upgrades and underground duct ' +
  'bank trenching.\n\n' +
  'To avoid stalling vehicle deliveries while awaiting grid reinforcement, ' +
  'leading operators adopted managed charging platforms combined with ' +
  'overhead pantograph dispensers. Instead of assigning one dedicated ' +
  'plug-in pedestal per parking stall, sequential dispenser architectures ' +
  'route high-power cabinets across three to four bays, automatically ' +
  'switching current as each bus reaches its target state of charge. Smart ' +
  'charge management algorithms ingest the next morning\'s dispatch table ' +
  'and prioritize buses scheduled for 180-mile express blocks while delaying ' +
  'shorter midday trippers until electricity tariffs hit their lowest tier ' +
  'between 1:00 a.m. and 4:00 a.m. Agencies using demand-charge capping ' +
  'reported 22 to 34 percent reductions in monthly utility bills compared ' +
  'with unmanaged plug-and-charge baselines.\n\n' +
  'Space constraints inside historic inner-city garages introduced a second ' +
  'set of hurdles. Ground-mounted charger cabinets consume valuable parking ' +
  'lanes and create collision hazards for tightly packed articulated ' +
  'coaches. Several agencies resolved this by installing steel mezzanines or ' +
  'suspended gantry rails that house power conversion gear overhead while ' +
  'lowering lightweight cable reels or inverted pantographs directly onto ' +
  'bus roofs. Although overhead steelwork increased upfront civil ' +
  'construction budgets by roughly 15 percent, it preserved 100 percent of ' +
  'existing stall capacity and simplified snow removal in northern ' +
  'climates.\n\n' +
  'Range Variability, Climate, and Thermal Management\n' +
  'Real-world route telemetry quickly demonstrated that catalog range ' +
  'figures measured on mild flat test tracks rarely hold across all four ' +
  'seasons. In temperate weather with moderate passenger loads, modern ' +
  'electric buses consistently achieved 1.8 to 2.1 kilowatt-hours per mile, ' +
  'aided heavily by regenerative braking that recaptured 25 to 35 percent ' +
  'of traction energy on stop-and-go urban corridors. During sub-freezing ' +
  'winters, however, resistive cabin heating and frequent door openings ' +
  'pushed energy draw up to 3.4 kilowatt-hours per mile, cutting effective ' +
  'range by nearly 40 percent on exposed suburban routes.\n\n' +
  'Operators responded with three complementary strategies. First, pre-' +
  'conditioning cabins and battery packs while vehicles remain tethered to ' +
  'depot shore power eliminated the initial thermal spike during pull-out. ' +
  'Second, newer procurements specified CO2 heat-pump HVAC systems and ' +
  'double-glazed side windows, trimming winter heating loads by roughly half ' +
  'compared with first-generation resistive heaters. Third, on ultra-long ' +
  'crosstown lines exceeding 220 daily miles, agencies installed ' +
  '450-kilowatt opportunity chargers at layover terminals. Brief six- to ' +
  'ten-minute top-ups between driver relief shifts allowed smaller, lighter ' +
  'battery packs to maintain uninterrupted 18-hour service without ' +
  'returning to the garage, though terminal chargers required careful ' +
  'coordination with municipal ' +
  'curb-space rules and real-time schedule recovery when traffic delays ' +
  'compressed layovers.\n\n' +
  'Operations, Dispatch Software, and Driver Technique\n' +
  'Integrating electric buses into daily dispatch exposed subtle mismatches ' +
  'in legacy scheduling tools originally built for diesel fleets that refuel ' +
  'in eight minutes. Dispatchers needed live visibility into each vehicle\'s ' +
  'state of charge, battery temperature, and charger health inside the same ' +
  'computer-aided dispatch console used to track schedule adherence. Early ' +
  'rollouts suffered unnecessary road calls when charger communications ' +
  'dropped silently overnight via broken OCPP telemetry links, leaving ' +
  'several morning buses half-charged at pull-out. Adding automated alerts ' +
  'thirty minutes after scheduled plug-in and cross-checking charge rates ' +
  'against expected kilowatt curves largely eliminated surprise morning ' +
  'shortfalls.\n\n' +
  'Operator driving style also emerged as a surprisingly large lever for ' +
  'energy efficiency. Telemetry across identical routes revealed up to an ' +
  '18 percent spread in kilowatt-hours per mile between the most and least ' +
  'efficient drivers. Smooth throttle modulation and early coasting ' +
  'maximized regenerative braking recapture before friction brakes engaged. ' +
  'Agencies that paired simulator onboarding with gentle dashboard coaching ' +
  'indicators saw average fleet consumption fall 7 to 9 percent within six ' +
  'months while also extending brake-pad service intervals past 120,000 ' +
  'miles—nearly triple the lifespan typical on diesel coaches.\n\n' +
  'Maintenance Economics, Battery Longevity, and Supply Chains\n' +
  'Across five-year total-cost-of-ownership audits, propulsion maintenance ' +
  'delivered clear savings once initial software teething issues subsided. ' +
  'Eliminating engine oil changes, diesel particulate filters, exhaust gas ' +
  'recirculation valves, and multi-speed automatic transmissions cut ' +
  'scheduled preventive maintenance labor hours by roughly 30 percent. ' +
  'However, high-voltage component diagnostics, cooling-loop pumps, low-' +
  'voltage 24-volt auxiliary batteries, and charger connector wear created ' +
  'new failure modes that required specialized high-voltage safety ' +
  'certification and dedicated spare-parts inventories.\n\n' +
  'Battery degradation proved noticeably slower than conservative early ' +
  'projections. Fleet packs cycling daily between 20 and 90 percent state ' +
  'of charge retained between 88 and 93 percent of nominal capacity after ' +
  'five years and 200,000 miles, putting most units on track to complete a ' +
  'full twelve-year transit service life without mid-life pack replacement—' +
  'or with a single targeted module rebalance rather than a full swap. ' +
  'Meanwhile, the biggest reliability bottleneck shifted away from the buses ' +
  'themselves toward charging hardware maintenance: torn cable jackets, ' +
  'failed liquid-cooled plug latches, and inconsistent firmware updates ' +
  'across mixed-vendor charger sites accounted for over half of all ' +
  'electrification-related service disruptions.\n\n' +
  'Standardization and Phased Rollout Recommendations\n' +
  'Drawing on these multi-year datasets, transit engineers now emphasize ' +
  'three procurement rules for agencies starting depot conversions. First, ' +
  'lock in open charging interoperability standards (OCPP 2.0.1 and ISO ' +
  '15118 plug-and-charge) alongside strict charger-uptime service-level ' +
  'agreements before breaking ground, so depots are never trapped in single-' +
  'vendor software ecosystems. Second, initiate utility interconnection ' +
  'studies and switchgear procurement at least two years ahead of vehicle ' +
  'orders, sizing conduit and transformer pads for eventual 100-percent yard ' +
  'electrification even if chargers are installed in phases. Third, invest ' +
  'early in mechanic apprenticeship programs and mobile diagnostic tooling ' +
  'so in-house shop crews can service both rolling stock and charger ' +
  'dispensers without waiting on manufacturer field technicians.\n\n' +
  'Cities that sequenced grid upgrades, depot redesign, scheduling software, ' +
  'and workforce training ahead of rapid bus deliveries achieved over 96 ' +
  'percent pull-out reliability by year three while cutting corridor ' +
  'greenhouse-gas emissions and ambient curbside noise dramatically. As ' +
  'battery pack prices continue to decline and standardized megawatt-scale ' +
  'depot architectures mature, transit planners expect the remaining cost ' +
  'premium over diesel coaches to narrow substantially over the next ' +
  'procurement cycle.';

// --- URL parameter helpers ---

function getPreference(): PerformancePreference {
  const preference =
    new URLSearchParams(window.location.search).get('preference') ?? 'auto';
  if (!VALID_PREFERENCES.includes(preference as PerformancePreference)) {
    throw new Error(
      `Unknown preference "${preference}", expected one of: ` +
      VALID_PREFERENCES.join(', '));
  }
  return preference as PerformancePreference;
}

// Applies the `?preference=` URL parameter to Summarizer options. `'auto'` is
// the WebIDL default and `preference` is gated behind
// `AISummarizationPerformancePreference`, so omit the key when `'auto'`.
function withPreference(
  options: SummarizerCreateOptions
): SummarizerCreateOptions {
  const preference = getPreference();
  return preference === 'auto' ? options : { ...options, preference };
}

// --- Measurement helpers ---

// Counts tokens in `text` relative to the session's fixed prompt template
// (`overhead = await session.measureInputUsage('')`).
async function countTextTokens(
  session: Summarizer,
  text: string,
  overhead: number
): Promise<number> {
  if (!text) return 0;
  const withText = await session.measureInputUsage(text);
  return Math.max(0, withText - overhead);
}

async function runSummarizerIteration(
  storyDef: SummarizerStoryDef,
  session: Summarizer
): Promise<StreamingMetrics> {
  const summarizeOptions =
    storyDef.summarizeOptions ?? DEFAULT_SUMMARIZE_OPTIONS;
  const streamRes = await measureStreamingRun(
    () => session.summarizeStreaming(storyDef.input, summarizeOptions));
  // Chrome wraps strings passed to measureInputUsage() in the full
  // SummarizeRequest template (options + sharedContext + system instructions).
  // Measure '' once without per-call context so it matches countTextTokens()
  // and fixed template overhead cancels out cleanly.
  const overhead = await session.measureInputUsage('');
  // Match language_model.ts countResponseTokens(): +1 accounts for the EOS
  // token so throughput and MTP acceptance rate stay comparable across APIs.
  // Note: Writing Assistance APIs buffer and strip trailing newlines in Chrome
  // (NewlineBuffer in
  // components/optimization_guide/core/model_execution/repetition_checker.cc),
  // which can drop trailing tokens from responseText and slightly skew token
  // counts and MTP acceptanceRate.
  const responseTokens =
    await countTextTokens(session, streamRes.responseText, overhead);
  const tokens = streamRes.responseText ? responseTokens + 1 : 0;

  return computeStreamingMetrics({
    streamRes,
    tokens,
    recordAcceptanceRate: storyDef.recordAcceptanceRate,
    countFirstChunkTokens: (chunk) => countTextTokens(session, chunk, overhead),
  });
}

// --- Stories ---

function createSummarizerStory(storyDef: SummarizerStoryDef): SummarizerStory {
  return Object.freeze({
    name: storyDef.name,
    createOptions: storyDef.createOptions,
    run: async (): Promise<SummarizerStoryMetrics> => {
      if (storyDef.recordAcceptanceRate && getPreference() === 'speed') {
        throw new Error(
          `${storyDef.name} requires speculative decoding (MTP), which is ` +
          'not supported with preference="speed".');
      }
      const {
        sessionCreationTimeMs,
        warmSessionCreationTimeMs,
        coldResult,
        warmResults,
      } = await runColdAndWarm({
        storyName: storyDef.name,
        createSession: () =>
          Summarizer.create(withPreference(storyDef.createOptions)),
        runIteration: (session) => runSummarizerIteration(storyDef, session),
      });

      const metrics: SummarizerStoryMetrics = {
        sessionCreationTimeMs,
        warmSessionCreationTimeMs,
        coldTimeToFirstTokenMs: coldResult.timeToFirstTokenMs,
        coldTotalPromptTimeMs: coldResult.totalTimeMs,
        coldTokensPerSecond: coldResult.tokensPerSecond,
        warmTimeToFirstTokenMs: warmResults.map(r => r.timeToFirstTokenMs),
        warmTotalPromptTimeMs: warmResults.map(r => r.totalTimeMs),
        warmTokensPerSecond: warmResults.map(r => r.tokensPerSecond),
      };
      if (storyDef.recordAcceptanceRate) {
        metrics.coldAcceptanceRate = coldResult.acceptanceRate;
        metrics.warmAcceptanceRate = warmResults.map(r => r.acceptanceRate);
      }
      return metrics;
    },
  });
}

const STORIES: Readonly<Record<string, SummarizerStory>> = Object.freeze({
  'tldr_short': createSummarizerStory({
    name: 'Summarizer TL;DR (Short)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'tldr',
      length: 'short',
    }),
    input: GRID_STORAGE_ARTICLE,
  }),
  'key_points_medium': createSummarizerStory({
    name: 'Summarizer Key Points (Medium)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'key-points',
      length: 'medium',
    }),
    input: RELEASE_REPORT_TEXT,
  }),
  'headline_short': createSummarizerStory({
    name: 'Summarizer Headline (Short)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'headline',
      length: 'short',
    }),
    input: GRID_STORAGE_ARTICLE,
  }),
  'long_article_tldr': createSummarizerStory({
    name: 'Summarizer Long Article TL;DR (Short)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'tldr',
      length: 'short',
    }),
    input: LONG_TRANSIT_ARTICLE,
  }),
  'teaser_context': createSummarizerStory({
    name: 'Summarizer Teaser (Shared + Per-Call Context)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'teaser',
      length: 'medium',
      expectedContextLanguages: Object.freeze(['en']),
      sharedContext:
        'This is a science and technology newsletter for general readers ' +
        'who want an intriguing preview of the main breakthrough.',
    }),
    input: GRID_STORAGE_ARTICLE,
    summarizeOptions: Object.freeze({
      context:
        'Highlight the practical impact on grid reliability during storms ' +
        'without giving away the final deployment bids.',
    }),
  }),
  'mtp_tldr': createSummarizerStory({
    name: 'MTP Summarizer TL;DR (Long)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'tldr',
      length: 'long',
    }),
    input: GRID_STORAGE_ARTICLE,
    recordAcceptanceRate: true,
  }),
  'mtp_key_points': createSummarizerStory({
    name: 'MTP Summarizer Key Points (Medium)',
    createOptions: Object.freeze({
      ...BASE_CREATE_OPTIONS,
      type: 'key-points',
      length: 'medium',
    }),
    input: RELEASE_REPORT_TEXT,
    recordAcceptanceRate: true,
  }),
});

const DEFAULT_STORIES = Object.freeze([
  'tldr_short',
  'key_points_medium',
  'headline_short',
  'long_article_tldr',
]);

// --- Results ---

// Formats a metric for its result card row: latencies (`*Ms`) in whole
// milliseconds, throughput (`*TokensPerSecond`) in t/sec, and ratios to two
// decimals. Arrays show their average.
function formatMetric(key: string, value: number | number[]): string {
  const shown = Array.isArray(value) ? average(value) : value;
  if (key.endsWith('Ms')) {
    return `${Math.round(shown)} ms`;
  }
  if (key.endsWith('TokensPerSecond')) {
    return `${shown.toFixed(2)} t/sec`;
  }
  return shown.toFixed(2);
}

function createStoryCard(
  story: SummarizerStory,
  storyMetrics: SummarizerStoryMetrics
): DocumentFragment {
  const template =
    document.getElementById('summarizer-story-card-template') as HTMLTemplateElement;
  const card = template.content.cloneNode(true) as DocumentFragment;
  card.querySelector('.story-name')!.textContent = story.name;
  card.querySelector('.story-badge')!.textContent =
    `${average(storyMetrics.warmTokensPerSecond).toFixed(2)} t/sec`;
  for (const row of card.querySelectorAll<HTMLElement>('[data-metric]')) {
    const metricName = row.dataset.metric!;
    const value = storyMetrics[metricName];
    if (value === undefined) {
      row.remove();
      continue;
    }
    row.querySelector('.result-value')!.textContent =
      formatMetric(metricName, value);
  }
  return card;
}

// The gauge shows warm tokens per second, averaged over stories.
function summarize(results: Record<string, SummarizerStoryMetrics>): Summary {
  const storyTps = Object.values(results).map(
    storyMetrics => average(storyMetrics.warmTokensPerSecond));
  return { value: average(storyTps).toFixed(2), label: 't/sec' };
}

export const API_CONFIG = Object.freeze<ApiConfig<
  SummarizerCreateOptions,
  SummarizerStoryMetrics
>>({
  name: 'summarizer',
  label: 'Summarizer',
  // OnDeviceModelService keeps model weights in memory until the 10s idle
  // timeout expires after session.destroy().
  needsOffload: true,
  defaultStories: DEFAULT_STORIES,
  stories: STORIES,
  isSupported: () => typeof Summarizer !== 'undefined',
  availability: (options) => Summarizer.availability(withPreference(options)),
  createSession: (options) => Summarizer.create(withPreference(options)),
  createStoryCard,
  summarize,
});
