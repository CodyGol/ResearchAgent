import Link from "next/link";

/** Switches the two NBA surfaces. ATS ROI is home. The settled ledger is /radar. */
export function ProductNav({ current }: { current: "ats" | "radar" }) {
  return (
    <nav aria-label="Products" className="flex shrink-0 flex-nowrap items-center gap-1.5">
      <Link href="/" aria-current={current === "ats" ? "page" : undefined} className={current === "ats" ? active : idle}>
        ATS ROI
      </Link>
      <Link href="/radar" aria-current={current === "radar" ? "page" : undefined} className={current === "radar" ? active : idle}>
        Ledger
      </Link>
    </nav>
  );
}

const link = "inline-flex min-h-[40px] items-center justify-center whitespace-nowrap rounded-full px-3.5 text-xs";
const active = `${link} bg-white font-medium text-zinc-950`;
const idle = `${link} border border-zinc-700 bg-zinc-900 text-zinc-400 hover:text-zinc-200`;
