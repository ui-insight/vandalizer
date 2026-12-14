const RUN_SCOPED_UPLOAD = /^chat-\d+-a\d+-\d+-/i

/** Remove only synthetic run prefixes; never elide a real source name. */
export function semanticSourceTitle(title: string): string {
  return title.replace(RUN_SCOPED_UPLOAD, '') || title
}

/** Use semantic labels only when they are unique within the current source list. */
export function collisionSafeSourceTitles(titles: string[]): string[] {
  const semantic = titles.map(semanticSourceTitle)
  const counts = new Map<string, number>()
  for (const title of semantic) counts.set(title, (counts.get(title) ?? 0) + 1)
  return titles.map((full, index) => (counts.get(semantic[index]) ?? 0) === 1 ? semantic[index] : full)
}
