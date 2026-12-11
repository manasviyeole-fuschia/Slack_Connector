export function SlackIcon({ size = 24 }: { size?: number }) {
  return (
    <div
      style={{
        width: size + 16,
        height: size + 16,
        minWidth: size + 16,
        borderRadius: "8px",
        border: "1px solid var(--border-default)",
        backgroundColor: "var(--bg-surface)",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
      }}
      aria-hidden="true"
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M6.2 14.5a2 2 0 1 1-2-2h2v2zm1 0a2 2 0 0 1 4 0v5a2 2 0 1 1-4 0v-5z"
          fill="#E01E5A"
        />
        <path
          d="M9.5 6.2a2 2 0 1 1 2-2v2h-2zm0 1a2 2 0 0 1 0 4h-5a2 2 0 1 1 0-4h5z"
          fill="#36C5F0"
        />
        <path
          d="M17.8 9.5a2 2 0 1 1 2 2h-2v-2zm-1 0a2 2 0 0 1-4 0v-5a2 2 0 1 1 4 0v5z"
          fill="#2EB67D"
        />
        <path
          d="M14.5 17.8a2 2 0 1 1-2 2v-2h2zm0-1a2 2 0 0 1 0-4h5a2 2 0 1 1 0 4h-5z"
          fill="#ECB22E"
        />
      </svg>
    </div>
  );
}
