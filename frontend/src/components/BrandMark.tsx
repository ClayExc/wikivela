export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
    >
      <rect width="32" height="32" rx="8" fill="#233d70" />
      <path
        d="M9 22.5L15.5 7.5L22.5 22.5L15.5 18.8L9 22.5Z"
        fill="#FFFFFF"
        fillOpacity="0.95"
      />
      <path
        d="M15.5 7.5L22.5 22.5L15.5 18.8V7.5Z"
        fill="#b1c8f7"
      />
    </svg>
  );
}
