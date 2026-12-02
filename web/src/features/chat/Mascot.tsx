import { motion, useReducedMotion } from "motion/react";

import { Shimmer } from "@/components/ai-elements/shimmer";
import { bellaHuman, bellaRobot, type MascotImage } from "@/lib/assets";
import { cn } from "@/lib/utils";

interface PictureProps {
  image: MascotImage;
  /** Rendered width in CSS pixels (used for `sizes`, width and height). */
  size: number;
  className?: string;
  /** Empty for decorative use (the default). */
  alt?: string;
  priority?: boolean;
}

function MascotPicture({ image, size, className, alt = "", priority = false }: PictureProps) {
  const height = Math.round(size / image.aspectRatio);
  return (
    <picture>
      <source type="image/avif" srcSet={image.avif} sizes={`${size}px`} />
      <img
        src={image.fallback}
        srcSet={image.webp}
        sizes={`${size}px`}
        width={size}
        height={height}
        alt={alt}
        loading={priority ? "eager" : "lazy"}
        decoding="async"
        className={cn("select-none object-contain", className)}
        draggable={false}
      />
    </picture>
  );
}

/** Bella's in-app avatar: the robot analyst in a soft brand-tinted circle. */
const AVATAR_SIZES = { sm: ["size-7", 28], md: ["size-9", 36] } as const;

export function BellaAvatar({ className, size = "md" }: { className?: string; size?: "sm" | "md" }) {
  const [sizeClass, px] = AVATAR_SIZES[size];
  return (
    <span
      className={cn(
        "flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-brand/10 ring-1 ring-brand/20",
        sizeClass,
        className,
      )}
      aria-hidden="true"
    >
      <MascotPicture image={bellaRobot} size={px} className="size-full scale-110" />
    </span>
  );
}

/** The welcome-screen hero: the human Bella (sign-in and welcome screens only). */
export function BellaHero({ className }: { className?: string }) {
  return (
    <span className={cn("relative isolate inline-block", className)}>
      {/* The artwork's Britam wordmark is dark blue: give it a light backdrop in dark mode. */}
      <span
        aria-hidden="true"
        className="absolute inset-[1%] -z-10 hidden rounded-full dark:block dark:bg-[radial-gradient(closest-side,oklch(0.95_0.015_255)_72%,oklch(0.95_0.015_255/0))]"
      />
      <MascotPicture image={bellaHuman} size={224} alt={bellaHuman.alt} priority className="block h-auto w-40 sm:w-56" />
    </span>
  );
}

/** Empty-state illustration: the robot analyst holding a dashboard. */
export function RobotIllustration({ className, size = 120 }: { className?: string; size?: number }) {
  return <MascotPicture image={bellaRobot} size={size} className={className} />;
}

/** Thinking indicator: the robot avatar breathing beside a shimmering status line. */
export function ThinkingIndicator({ label }: { label: string }) {
  const reduce = useReducedMotion();
  return (
    <div className="flex items-center gap-3 text-sm text-muted-foreground">
      <motion.span
        className="relative inline-flex"
        animate={reduce ? undefined : { y: [0, -2, 0] }}
        transition={reduce ? undefined : { duration: 1.6, repeat: Infinity, ease: "easeInOut" }}
      >
        <span className="absolute inset-0 rounded-full bg-brand/25 motion-safe:animate-ping" />
        <BellaAvatar size="sm" />
      </motion.span>
      {reduce ? <span>{label}…</span> : <Shimmer as="span">{`${label}…`}</Shimmer>}
    </div>
  );
}
