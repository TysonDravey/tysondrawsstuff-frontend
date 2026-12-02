import Link from 'next/link';

/** "All posters | 8×10 prints" switch at the top of the poster listings (hidden until some 8×10s exist). */
export default function PrintSizeSwitch({ current, smallCount }: { current: 'posters' | 'small'; smallCount: number }) {
  if (smallCount === 0) return null;
  const tab = (active: boolean) =>
    `px-4 py-1.5 rounded-sm text-sm font-semibold transition-colors ${
      active ? 'bg-primary text-primary-foreground' : 'text-soft hover:text-foreground'
    }`;
  return (
    <nav aria-label="Print size" className="mb-6 inline-flex gap-1 rounded border border-border bg-card p-1">
      <Link href="/posters/" className={tab(current === 'posters')} aria-current={current === 'posters' ? 'page' : undefined}>
        All posters
      </Link>
      <Link href="/posters/8x10/" className={tab(current === 'small')} aria-current={current === 'small' ? 'page' : undefined}>
        8×10 prints ({smallCount})
      </Link>
    </nav>
  );
}
