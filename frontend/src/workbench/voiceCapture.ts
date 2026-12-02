export function shouldUseServerRecorder(
  sttConfigured: boolean,
  hasWebSpeech: boolean,
  canRecord: boolean,
): boolean {
  return (sttConfigured || !hasWebSpeech) && canRecord
}
