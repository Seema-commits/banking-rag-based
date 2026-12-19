import { useCallback, useEffect, useRef, useState } from "react";

const TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];

export const recordingSupported = () =>
  typeof window !== "undefined" && !!navigator.mediaDevices?.getUserMedia && typeof window.MediaRecorder !== "undefined";

// Microphone recording for one short question. start() asks for permission and begins; stop() finishes
// and calls onDone(blob); cancel() throws the recording away. It stops by itself after maxSeconds.
export function useRecorder({ maxSeconds = 30, onDone, onError }) {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const recorder = useRef(null);
  const stream = useRef(null);
  const chunks = useRef([]);
  const timer = useRef(null);
  const discard = useRef(false);
  const callbacks = useRef({ onDone, onError });
  callbacks.current = { onDone, onError };

  const release = useCallback(() => {
    clearInterval(timer.current);
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    recorder.current = null;
    setRecording(false);
  }, []);

  const stop = useCallback(() => {
    if (recorder.current?.state === "recording") recorder.current.stop();
  }, []);

  const cancel = useCallback(() => {
    discard.current = true;
    if (recorder.current?.state === "recording") recorder.current.stop();
    else release();
  }, [release]);

  const start = useCallback(async () => {
    if (recorder.current) return;
    try {
      stream.current = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      callbacks.current.onError?.(
        err?.name === "NotAllowedError" || err?.name === "SecurityError"
          ? "Microphone access is blocked. Allow it in your browser's address bar, or type your question."
          : err?.name === "NotFoundError"
            ? "No microphone was found. You can type your question instead."
            : "I couldn't start the microphone. You can type your question instead."
      );
      return;
    }
    const mimeType = TYPES.find((t) => MediaRecorder.isTypeSupported?.(t));
    const rec = new MediaRecorder(stream.current, mimeType ? { mimeType } : undefined);
    chunks.current = [];
    discard.current = false;
    rec.ondataavailable = (e) => e.data.size && chunks.current.push(e.data);
    rec.onstop = () => {
      const blob = new Blob(chunks.current, { type: rec.mimeType || mimeType || "audio/webm" });
      const keep = !discard.current;
      release();
      if (keep) callbacks.current.onDone?.(blob);
    };
    rec.onerror = () => {
      release();
      callbacks.current.onError?.("The recording failed. Please try again or type your question.");
    };
    recorder.current = rec;
    rec.start();
    setSeconds(0);
    setRecording(true);
    const began = Date.now();
    timer.current = setInterval(() => {
      const s = Math.floor((Date.now() - began) / 1000);
      setSeconds(s);
      if (s >= maxSeconds) stop();
    }, 250);
  }, [maxSeconds, release, stop]);

  useEffect(() => () => { discard.current = true; clearInterval(timer.current); stream.current?.getTracks().forEach((t) => t.stop()); }, []);

  return { recording, seconds, start, stop, cancel };
}
