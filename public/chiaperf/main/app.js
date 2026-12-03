import { API_CONFIG as DECISION_MODEL_API } from './apis/decision_model.js';
import { API_CONFIG as LANGUAGE_MODEL_API } from './apis/language_model.js';
import { API_CONFIG as LANGUAGE_MODEL_QUALITY_API }
  from './apis/language_model_quality.js';
import { API_CONFIG as SUMMARIZER_API } from './apis/summarizer.js';
import { offloadModel, setProgress, updateUI } from './runner.js';

const startBtn = document.getElementById('start-button');
const resultsPanel = document.getElementById('results-panel');
const resDownload = document.getElementById('res-download');
const storyResults = document.getElementById('story-results');

startBtn.disabled = true;

const DEFAULT_API_NAME = 'language_model';
const API_CONFIGS = Object.freeze([
  LANGUAGE_MODEL_API,
  LANGUAGE_MODEL_QUALITY_API,
  DECISION_MODEL_API,
  SUMMARIZER_API,
]);

function getApiConfig(apiName) {
  const apiConfig = API_CONFIGS.find(config => config.name === apiName);
  if (!apiConfig) {
    throw new Error(`Unknown API name: ${apiName}`);
  }
  return apiConfig;
}

function parseCsv(param) {
  return param.split(',').map(item => item.trim()).filter(Boolean);
}

function getStoryEntries() {
  const urlParams = new URLSearchParams(window.location.search);
  const apiParam = urlParams.get('api')?.trim();
  const storiesParam = urlParams.get('stories')?.trim();

  // 1. No URL params: run the default API's default stories.
  if (!apiParam && !storiesParam) {
    const defaultApi = getApiConfig(DEFAULT_API_NAME);
    return defaultApi.defaultStories.map(storyKey => ({
      apiConfig: defaultApi,
      storyKey,
      story: defaultApi.stories[storyKey],
    }));
  }

  // 2. Qualified "?stories=api:story,..." format (APIs are inferred from
  // stories; any legacy "?api=" param is ignored).
  if (storiesParam?.includes(':')) {
    // flattenResults() emits "<storyKey>.<metricKey>" without an API prefix:
    // dedupe repeats of the same (api, storyKey), but reject cross-API
    // collisions that would silently overwrite metrics.
    const entriesByKey = new Map();
    for (const specifier of parseCsv(storiesParam)) {
      const parts = specifier.split(':');
      if (parts.length !== 2 || !parts[0] || !parts[1]) {
        throw new Error(`Invalid story specifier: "${specifier}".`);
      }
      const [apiName, storyKey] = parts;
      const apiConfig = getApiConfig(apiName);
      if (!Object.hasOwn(apiConfig.stories, storyKey)) {
        throw new Error(`Unknown story "${storyKey}" for API "${apiName}".`);
      }
      const existing = entriesByKey.get(storyKey);
      if (existing) {
        if (existing.apiConfig === apiConfig) {
          continue;
        }
        throw new Error(
          `Duplicate story key "${storyKey}" across APIs ` +
          `"${existing.apiConfig.name}" and "${apiConfig.name}".`);
      }
      entriesByKey.set(storyKey, {
        apiConfig,
        storyKey,
        story: apiConfig.stories[storyKey],
      });
    }
    return Array.from(entriesByKey.values());
  }

  // 3. Legacy single-API backwards compatibility ("?api=<api>" and/or bare
  // "?stories=s1,s2"). Intended to be removed once callers migrate to
  // "?stories=api:story,...".
  const apiConfig = getApiConfig(apiParam || DEFAULT_API_NAME);
  const storyKeys = storiesParam ?
    Array.from(new Set(parseCsv(storiesParam))) :
    apiConfig.defaultStories;
  const entries = [];
  for (const storyKey of storyKeys) {
    if (!Object.hasOwn(apiConfig.stories, storyKey)) {
      console.warn(`Skipping invalid story key: ${storyKey}`);
      continue;
    }
    entries.push({
      apiConfig,
      storyKey,
      story: apiConfig.stories[storyKey],
    });
  }
  return entries;
}

function summarizeResults(executedEntries) {
  const entriesByApi = Map.groupBy(executedEntries, e => e.apiConfig);
  if (entriesByApi.size === 1) {
    const [[apiConfig, apiEntries]] = entriesByApi.entries();
    const apiResults = Object.fromEntries(
      apiEntries.map(e => [e.storyKey, e.storyMetrics]));
    return apiConfig.summarize(apiResults);
  }
  return { value: String(executedEntries.length), label: 'stories' };
}

async function runStory(story) {
  console.log(`Running story: ${story.name}`);
  updateUI('running', `Initializing ${story.name}...`, '--', 'Loading');
  setProgress(0);

  try {
    return await story.run();
  } catch (e) {
    console.error(`Error in runStory for ${story.name}:`, e);
    throw e;
  }
}

function flattenResults(results) {
  const flattened = {};
  for (const [storyKey, storyMetrics] of Object.entries(results)) {
    if (storyKey.includes('.')) {
      throw new Error(
        `storyKey "${storyKey}" cannot contain delimiter "."`);
    }
    for (const [metricKey, val] of Object.entries(storyMetrics)) {
      if (metricKey.includes('.')) {
        throw new Error(
          `metricKey "${metricKey}" cannot contain delimiter "."`);
      }
      flattened[`${storyKey}.${metricKey}`] = val;
    }
  }
  return flattened;
}

const USABLE_AVAILABILITIES = Object.freeze([
  'available',
  'downloadable',
  'downloading',
]);

// TODO(https://crbug.com/549798622): We should rename this and the
// associated metrics since they also include session creation.
async function downloadModel(apiConfig, initialOptions) {
  const availability = await apiConfig.availability(initialOptions);
  if (!USABLE_AVAILABILITIES.includes(availability)) {
    throw new Error(
      `${apiConfig.label} model not available (status: ${availability})`);
  }

  if (availability === 'available') {
    setProgress(100);
    return { downloadTimeMs: 0, downloaded: false, offloaded: false };
  }

  updateUI('running', 'Downloading model...', '--', 'Loading');
  setProgress(0);

  const monitor = (m) => {
    m.addEventListener('downloadprogress', (e) => {
      const pct = Math.round((e.loaded / e.total) * 100);
      setProgress(pct);
      updateUI(
        'running', `Downloading Model: ${pct}%`, pct + '%',
        'Downloading');
    });
  };

  const startCreate = performance.now();
  const initialSession =
    await apiConfig.createSession({ ...initialOptions, monitor });
  const endCreate = performance.now();
  initialSession.destroy();

  if (apiConfig.needsOffload) {
    await offloadModel();
  }
  return {
    downloadTimeMs: endCreate - startCreate,
    downloaded: true,
    offloaded: apiConfig.needsOffload,
  };
}

async function selectDownloadStory(apiConfig, apiEntries) {
  // Prefer the first supported story for initial model download/warmup so
  // story ordering does not cause an unsupported story (e.g. teaser_context
  // under ?preference=speed) to fail before the per-story skip loop.
  let firstStatus = null;
  for (const { story } of apiEntries) {
    const status = await apiConfig.availability(story.createOptions);
    if (firstStatus === null) {
      firstStatus = status;
    }
    if (USABLE_AVAILABILITIES.includes(status)) {
      return story;
    }
  }
  throw new Error(
    `${apiConfig.label} model not available (status: ${firstStatus})`);
}

async function preflightDownloadStories(storyEntries) {
  const entriesByApi = Map.groupBy(storyEntries, e => e.apiConfig);
  const downloadStories = new Map();
  for (const [apiConfig, apiEntries] of entriesByApi.entries()) {
    downloadStories.set(
      apiConfig.name, await selectDownloadStory(apiConfig, apiEntries));
  }
  return downloadStories;
}

async function runAITest(apiConfigs, storyEntries) {
  startBtn.disabled = true;
  window.testStatus = 'running';
  resultsPanel.classList.remove('visible');
  storyResults.replaceChildren();

  try {
    for (const apiConfig of apiConfigs) {
      if (!apiConfig.isSupported()) {
        throw new Error(
          `${apiConfig.label} API is not available. ` +
          'Ensure experimental flags are enabled.');
      }
    }

    if (storyEntries.length === 0) {
      throw new Error('No valid stories were executed.');
    }

    // Preflight per-API availability before running any stories so an
    // unavailable later API fails fast without wasting earlier runs/offloads.
    const downloadStories = await preflightDownloadStories(storyEntries);

    const results = {};
    const executedEntries = [];
    const downloadTimesByApi = new Map();
    let needsOffloadBeforeNext = false;

    for (const entry of storyEntries) {
      const { apiConfig, storyKey, story } = entry;
      if (!downloadTimesByApi.has(apiConfig.name)) {
        const downloadStory = downloadStories.get(apiConfig.name);
        const downloadRes =
          await downloadModel(apiConfig, downloadStory.createOptions);
        downloadTimesByApi.set(apiConfig.name, downloadRes.downloadTimeMs);
        // If downloadModel() created a session, reflect whether it already
        // waited out the idle offload timeout (avoiding a redundant sleep) or
        // left weights warm for a needsOffload=false API.
        if (downloadRes.downloaded) {
          needsOffloadBeforeNext = !downloadRes.offloaded;
        }
      }

      const supportStatus =
        await apiConfig.availability(story.createOptions);
      if (supportStatus !== 'available') {
        console.log(
          `Model does not support capabilities for ${storyKey} ` +
          `(status: ${supportStatus}). Skipping story.`);
        continue;
      }

      if (needsOffloadBeforeNext && apiConfig.needsOffload) {
        await offloadModel();
      }
      const storyMetrics = await runStory(story);
      results[storyKey] = storyMetrics;
      executedEntries.push({ apiConfig, storyKey, story, storyMetrics });
      needsOffloadBeforeNext = true;
    }

    if (executedEntries.length === 0) {
      throw new Error('No valid stories were executed.');
    }

    window.metrics = flattenResults(results);
    const firstDownloadTimeMs = downloadTimesByApi.values().next().value ?? 0;
    window.metrics.downloadTimeMs = firstDownloadTimeMs;
    if (downloadTimesByApi.size > 1) {
      for (const [apiName, ms] of downloadTimesByApi.entries()) {
        window.metrics[`downloadTimeMs_${apiName}`] = ms;
      }
    }

    window.testStatus = 'success';

    let totalDownloadTimeMs = 0;
    for (const ms of downloadTimesByApi.values()) {
      totalDownloadTimeMs += ms;
    }
    resDownload.textContent = totalDownloadTimeMs > 0 ?
      Math.round(totalDownloadTimeMs) + ' ms' :
      'Cached (0 ms)';

    for (const { apiConfig, story, storyMetrics } of executedEntries) {
      storyResults.appendChild(apiConfig.createStoryCard(story, storyMetrics));
    }

    resultsPanel.classList.add('visible');

    const { value, label } = summarizeResults(executedEntries);
    updateUI('success', 'Benchmark Completed!', value, label);
    return window.metrics;

  } catch (e) {
    window.testStatus = 'failed';
    setProgress(0);
    updateUI('failed', 'Failed: ' + e.message, 'ERR', 'Error');
    throw e;
  }
}

function init() {
  let storyEntries;
  try {
    storyEntries = getStoryEntries();
  } catch (e) {
    console.error('Failed to load benchmark configuration:', e);
    window.testStatus = 'failed';
    updateUI('failed', 'Failed: ' + e.message, 'ERR', 'Error');
    return;
  }

  const apiConfigs = Array.from(new Set(storyEntries.map(e => e.apiConfig)));
  const labels = apiConfigs.map(c => c.label).join(' + ');
  document.getElementById('subtitle').textContent =
    labels ? `${labels} E2E Performance` : 'E2E Performance';
  window.testStatus = 'waiting';
  updateUI('waiting', 'Ready', '--', 'Ready');
  startBtn.disabled = false;
  startBtn.addEventListener(
    'click', () => runAITest(apiConfigs, storyEntries));
}

if (document.readyState === 'complete') {
  init();
} else {
  window.addEventListener('load', init);
}
