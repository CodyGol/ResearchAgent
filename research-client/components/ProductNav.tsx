import Link from "next/link";

/** Switches the two NBA surfaces. ATS ROI is home. Live Radar is /radar. */
export function ProductNav({ current }: { current: "ats" | "radar" }) {
  return (
    <nav aria-label="Products" className="flex items-center gap-1">
      <Link
        href="/"
        aria-current={current === "ats" ? "page" : undefined}
        className={current === "ats" ? active : idle}
      >
        ATS ROI
      </Link>
      <Link
        href="/radar"
        aria-current={current === "radar" ? "page" : undefined}
        className={current === "radar" ? active : idle}
      >
        Live Radar
      </Link>
    </nav>
  );
}

const active = "rounded-full bg-white px-3 py-1 text-xs font-medium text-zinc-950";
const idle = "rounded-full border border-zinc-700 bg-zinc-900 px-3 py-1 text-xs text-zinc-400 hover:text-zinc-200";
