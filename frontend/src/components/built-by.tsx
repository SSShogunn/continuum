import { cn } from "@/lib/utils";

export const AUTHOR_NAME = "Aman Singh";
export const AUTHOR_URL = "https://github.com/SSShogunn";

export function BuiltBy({ className }: { className?: string }) {
  return (
    <span className={className}>
      Built by{" "}
      <a
        href={AUTHOR_URL}
        target="_blank"
        rel="noopener noreferrer"
        className={cn("underline underline-offset-2 transition-colors hover:text-foreground")}
      >
        {AUTHOR_NAME}
      </a>
    </span>
  );
}
