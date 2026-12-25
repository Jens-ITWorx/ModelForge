/**
 * The ModelForge mark: an M cut from two mating halves with a parting line between them, the way a
 * foundry pattern is split. The left half is the model (chalk), the right half the casting (heat).
 */
export function BrandMark({ size = 24 }: { size?: number }) {
  return <svg className="brand-glyph" width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
    <path className="mark-model" d="M2 27V5h6.6l6.6 11v9.4L8.4 14.2V27z" />
    <path className="mark-cast" d="M30 27V5h-6.6l-6.6 11v9.4l6.8-11.2V27z" />
  </svg>;
}
