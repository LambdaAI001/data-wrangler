import { bellaHuman, bellaRobot, type MascotImage } from "@/lib/assets";
import { cn } from "@/lib/utils";

interface MascotProps {
  /** "robot" in the app; "human" only on the sign-in and welcome screens. */
  kind?: "robot" | "human";
  /** Rendered width in CSS pixels (the image is square), used for `sizes` and to avoid layout shift. */
  size: number;
  /** Empty for decorative use (the default); pass text when the image carries meaning. */
  alt?: string;
  className?: string;
  /** Load eagerly with high priority (above-the-fold hero images). */
  priority?: boolean;
}

/** One of Bella's mascots from the optimized AVIF/WebP set, with fixed dimensions. */
export function Mascot({ kind = "robot", size, alt = "", className, priority }: MascotProps) {
  const image: MascotImage = kind === "human" ? bellaHuman : bellaRobot;
  const sizes = `${size}px`;
  return (
    <picture className={cn("block shrink-0", className)}>
      <source type="image/avif" srcSet={image.avif} sizes={sizes} />
      <img
        src={image.fallback}
        srcSet={image.webp}
        sizes={sizes}
        alt={alt}
        width={size}
        height={Math.round(size / image.aspectRatio)}
        loading={priority ? "eager" : "lazy"}
        decoding="async"
        fetchPriority={priority ? "high" : "auto"}
        className="block h-auto w-full select-none"
        draggable={false}
      />
    </picture>
  );
}

/** The small Bella logo mark: the robot in a rounded tile with Britam's red dot. */
export function BellaMark({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "relative inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-brand/10 ring-1 ring-brand/15",
        className,
      )}
      aria-hidden="true"
    >
      <Mascot size={28} className="size-7" priority />
      <span className="absolute -top-0.5 -right-0.5 size-2 rounded-full bg-brand-red ring-2 ring-sidebar" />
    </span>
  );
}
