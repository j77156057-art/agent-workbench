export function encodeTask(task: string): string {
  const bytes = new TextEncoder().encode(task)
  let binary = ''
  bytes.forEach(byte => { binary += String.fromCharCode(byte) })
  return btoa(binary)
}
