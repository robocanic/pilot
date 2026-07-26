export function shouldFollowLatest(
  scrollHeight: number,
  scrollTop: number,
  clientHeight: number,
  tolerance: number,
): boolean {
  return scrollHeight - scrollTop - clientHeight <= tolerance;
}
