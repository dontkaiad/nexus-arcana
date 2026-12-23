// Icon wrappers (duotone weight).
import { BookOpen as PhBookOpen, Flame as PhFlame, Moon as PhMoon, Sparkle as PhSparkle } from "@phosphor-icons/react";

export const Moon = ({ strokeWidth, stroke, ...rest }) => <PhMoon {...rest} weight="duotone" />;

export const Sparkles = ({ strokeWidth, stroke, ...rest }) => <PhSparkle {...rest} weight="duotone" />;

export const Flame = ({ strokeWidth, stroke, ...rest }) => <PhFlame {...rest} weight="duotone" />;

export const BookOpen = ({ strokeWidth, stroke, ...rest }) => <PhBookOpen {...rest} weight="duotone" />;
