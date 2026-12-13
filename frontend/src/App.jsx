import React, { useEffect, useState } from 'react';
import Sidebar from './components/Sidebar';
import PatternWorkspace from './components/PatternWorkspace';
import { PATTERNS } from './data/patternsData';

const DEFAULT_MODELS = {
  gemini: 'gemini-3.8-flash',
  openai: 'gpt-4o-mini',
  anthropic: 'claude-3-5-sonnet-latest',
  ollama: 'llama3.2',
};

export default function App() {
  const [selectedPatternId, setSelectedPatternId] = useState('p01');
  const [provider, setProvider] = useState('gemini');
  const [modelName, setModelName] = useState('');
  const [availableKeys, setAvailableKeys] = useState({ gemini: true, openai: false, anthropic: false, ollama: true });
  const [defaultModels, setDefaultModels] = useState(DEFAULT_MODELS);
  const [temperature, setTemperature] = useState(0.2);
  const [targetFormat, setTargetFormat] = useState('Executive Brief');
  const [inputText, setInputText] = useState(PATTERNS[0].sampleInput || '');
  const [events, setEvents] = useState([]);
  const [isRunning, setIsRunning] = useState(false);
  const [abortController, setAbortController] = useState(null);
  const [pendingHitl, setPendingHitl] = useState(null);

  useEffect(() => {
    fetch('/api/health')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data) return;
        if (data.default_provider) setProvider(data.default_provider);
        if (data.available_keys) setAvailableKeys(data.available_keys);
        if (data.default_models) setDefaultModels(data.default_models);
      })
      .catch(() => {});
  }, []);

  const selectedPattern = PATTERNS.find((p) => p.id === selectedPatternId) || PATTERNS[0];

  const handleSelectPattern = (id) => {
    setSelectedPatternId(id);
    const pat = PATTERNS.find((p) => p.id === id);
    if (pat?.sampleInput) {
      setInputText(pat.sampleInput);
    }
    setEvents([]);
    setPendingHitl(null);
  };

  const streamSSE = async (url, payload, signal) => {
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    });
    if (!response.ok) {
      throw new Error(`HTTP Error: ${response.status} ${response.statusText}`);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const eventData = JSON.parse(line.substring(6));
            setEvents((prev) => [...prev, eventData]);
            if (eventData.step === 'hitl_interrupt' && eventData.data?.thread_id) {
              setPendingHitl(eventData.data);
            }
          } catch (err) {
            console.warn('Failed to parse SSE payload:', line);
          }
        }
      }
    }
  };

  const handleRun = async () => {
    if (!selectedPattern.endpoint) return;

    setIsRunning(true);
    setEvents([]);
    setPendingHitl(null);

    const controller = new AbortController();
    setAbortController(controller);

    try {
      await streamSSE(
        selectedPattern.endpoint,
        {
          input_text: inputText,
          target_format: targetFormat,
          provider: provider,
          model_name: modelName.trim() || null,
          temperature: temperature,
        },
        controller.signal
      );
    } catch (err) {
      if (err.name !== 'AbortError') {
        setEvents((prev) => [
          ...prev,
          {
            step: 'error',
            node: 'Client Error',
            content: `Connection failed: ${err.message}`,
            status: 'failed',
          },
        ]);
      }
    } finally {
      setIsRunning(false);
      setAbortController(null);
    }
  };

  const handleHitlResume = async (decision, editedDetails = '') => {
    if (!selectedPattern.resumeEndpoint || !pendingHitl?.thread_id) return;
    const threadId = pendingHitl.thread_id;
    setPendingHitl(null);
    setIsRunning(true);
    const controller = new AbortController();
    setAbortController(controller);
    try {
      await streamSSE(
        selectedPattern.resumeEndpoint,
        {
          thread_id: threadId,
          decision,
          edited_details: editedDetails,
          provider,
          model_name: modelName.trim() || null,
          temperature,
        },
        controller.signal
      );
    } catch (err) {
      if (err.name !== 'AbortError') {
        setEvents((prev) => [
          ...prev,
          {
            step: 'error',
            node: 'HITL Resume Error',
            content: `Resume failed: ${err.message}`,
            status: 'failed',
          },
        ]);
      }
    } finally {
      setIsRunning(false);
      setAbortController(null);
    }
  };

  const handleStop = () => {
    if (abortController) {
      abortController.abort();
      setIsRunning(false);
      setEvents((prev) => [
        ...prev,
        {
          step: 'stopped',
          node: 'Pipeline Aborted',
          content: 'Execution manually cancelled by user.',
          status: 'failed',
        },
      ]);
    }
  };

  const handleReset = () => {
    setEvents([]);
  };

  return (
    <div className="flex h-screen bg-slate-950 text-slate-100 overflow-hidden font-sans">
      <Sidebar
        patterns={PATTERNS}
        selectedPatternId={selectedPatternId}
        onSelectPattern={handleSelectPattern}
      />
      <PatternWorkspace
        pattern={selectedPattern}
        isRunning={isRunning}
        events={events}
        inputText={inputText}
        setInputText={setInputText}
        targetFormat={targetFormat}
        setTargetFormat={setTargetFormat}
        provider={provider}
        setProvider={(p) => { setProvider(p); setModelName(''); }}
        modelName={modelName}
        setModelName={setModelName}
        availableKeys={availableKeys}
        defaultModels={defaultModels}
        temperature={temperature}
        setTemperature={setTemperature}
        onRun={handleRun}
        onStop={handleStop}
        onReset={handleReset}
        pendingHitl={pendingHitl}
        onHitlResume={handleHitlResume}
      />
    </div>
  );
}

