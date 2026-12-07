// Read a reply aloud with the browser's built-in voice.
// The status always returns to idle, including when the browser has no voice or blocks speech.
export function speak(text, setStatus) {
  setStatus('idle')
  if (!('speechSynthesis' in window)) return
  window.speechSynthesis.cancel()
  const u = new SpeechSynthesisUtterance(text)
  u.lang = 'en-IN'; u.rate = 0.95
  u.onstart = () => setStatus('speaking')
  u.onend = () => setStatus('idle')
  u.onerror = () => setStatus('idle')
  window.speechSynthesis.speak(u)
}
