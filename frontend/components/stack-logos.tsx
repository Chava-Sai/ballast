import {
  siDocker,
  siFastapi,
  siGrafana,
  siNextdotjs,
  siOnnx,
  siOpentelemetry,
  siPostgresql,
  siPrometheus,
  siPython,
  siQdrant,
  siThreedotjs,
  type SimpleIcon,
} from "simple-icons";

/** The open-source stack Ballast is built on (Simple Icons, CC0; marks belong to their owners). */
const STACK: SimpleIcon[] = [
  siPython,
  siFastapi,
  siQdrant,
  siOnnx,
  siOpentelemetry,
  siPrometheus,
  siGrafana,
  siPostgresql,
  siNextdotjs,
  siThreedotjs,
  siDocker,
];

export function StackLogos() {
  return (
    <ul className="flex flex-wrap items-center justify-center gap-x-9 gap-y-5" aria-label="Built with">
      {STACK.map((icon) => (
        <li key={icon.slug} className="flex items-center gap-2 text-ink-3 transition-colors duration-200 hover:text-ink">
          <svg viewBox="0 0 24 24" className="h-5 w-5 fill-current" aria-hidden>
            <path d={icon.path} />
          </svg>
          <span className="text-[14px] font-medium">{icon.title}</span>
        </li>
      ))}
    </ul>
  );
}
