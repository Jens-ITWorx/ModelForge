import type { ConfigurationSetting, ConfigurationSource } from "../lib/api";

const configurationSourceLabels: Record<ConfigurationSource, string> = {
  pydantic_default: "Pydantic default",
  initialization: "Application initialization",
  process_environment: "Process environment",
  dotenv: ".env file",
  secrets_file: "Secrets directory",
  runtime_update: "In-memory update",
  operator_override: "Operator override",
};

export function configurationSourceText(source: ConfigurationSource): string {
  return configurationSourceLabels[source];
}

export function configurationValidationText(
  setting: ConfigurationSetting,
  settings: ConfigurationSetting[],
): string | null {
  const rules = setting.validation_rules ?? {};
  const bounds: string[] = [];
  if (typeof rules.minimum === "number") bounds.push(`at least ${rules.minimum}`);
  if (typeof rules.exclusiveMinimum === "number") bounds.push(`greater than ${rules.exclusiveMinimum}`);
  if (typeof rules.maximum === "number") bounds.push(`at most ${rules.maximum}`);
  if (typeof rules.exclusiveMaximum === "number") bounds.push(`less than ${rules.exclusiveMaximum}`);
  if (typeof rules.maxLength === "number") bounds.push(`no more than ${rules.maxLength} characters`);

  const parts = bounds.length ? [`Allowed: ${bounds.join(" and ")}.`] : [];
  if (typeof rules.less_than_setting === "string") {
    const related = settings.find((candidate) => candidate.key === rules.less_than_setting);
    const name = related?.display_name || rules.less_than_setting.replaceAll("_", " ");
    parts.push(`Must be less than ${name}.`);
  }
  return parts.length ? parts.join(" ") : null;
}
