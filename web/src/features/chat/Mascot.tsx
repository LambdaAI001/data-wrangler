import { motion, useReducedMotion } from "motion/react";

import { Shimmer } from "@/components/ai-elements/shimmer";
import { bellaFace, bellaHuman, type MascotImage } from "@/lib/assets";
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

/** Bella's in-app avatar: her face in a soft brand-tinted circle. */
const AVATAR_SIZES = { sm: ["size-7", 28], md: ["size-9", 36] } as const;

interface BellaAvatarProps {
  className?: string;
  size?: "sm" | "md";
  /** Bella is working on an answer: the avatar breathes and pulses. */
  working?: boolean;
}

export function BellaAvatar({ className, size = "md", working = false }: BellaAvatarProps) {
  const [sizeClass, px] = AVATAR_SIZES[size];
  const reduce = useReducedMotion();
  const animate = working && !reduce;
  return (
    <motion.span
      className={cn("relative inline-flex shrink-0", className)}
      animate={animate ? { y: [0, -2, 0] } : { y: 0 }}
      transition={animate ? { duration: 1.6, repeat: Infinity, ease: "easeInOut" } : { duration: 0.2 }}
      aria-hidden="true"
    >
      {working && <span className="absolute inset-0 rounded-full bg-brand/25 motion-safe:animate-ping" />}
      <span
        className={cn(
          "relative flex items-center justify-center overflow-hidden rounded-full bg-brand/10 ring-1 ring-brand/20",
          sizeClass,
        )}
      >
        <MascotPicture image={bellaFace} size={px} className="size-full" />
      </span>
    </motion.span>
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

/** Empty- and error-state illustration: Bella's face. */
export function BellaIllustration({ className, size = 120 }: { className?: string; size?: number }) {
  return <MascotPicture image={bellaFace} size={size} className={className} />;
}

/**
 * Thinking indicator: a shimmering status line. Inside an answer the turn's own avatar
 * shows Bella working; pass ``withAvatar`` only where no avatar is shown already.
 */
export function ThinkingIndicator({ label, withAvatar = false }: { label: string; withAvatar?: boolean }) {
  const reduce = useReducedMotion();
  return (
    <div className="flex min-h-9 items-center gap-3 text-sm text-muted-foreground">
      {withAvatar && <BellaAvatar working />}
      {reduce ? <span>{label}…</span> : <Shimmer as="span">{`${label}…`}</Shimmer>}
    </div>
  );
}
