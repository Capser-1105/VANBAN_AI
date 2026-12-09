/** Folded-document silhouette; the open V doubles as an intelligence pathway. */
export default function SystemLogo({ size = 42 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      aria-hidden="true"
      className="system-logo"
    >
      <path d="M14 4h24l16 16v32a8 8 0 0 1-8 8H14a8 8 0 0 1-8-8V12a8 8 0 0 1 8-8Z" fill="#BD3045" />
      <path d="M38 4v11a5 5 0 0 0 5 5h11L38 4Z" fill="#E6A0AE" />
      <path
        d="m19 29 11 17 12-19"
        stroke="white"
        strokeWidth="6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="44" cy="25" r="4" fill="#BD3045" />
      <circle cx="44" cy="25" r="2.5" fill="white" />
    </svg>
  );
}
