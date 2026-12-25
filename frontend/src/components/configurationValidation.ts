import type { ConfigurationSetting, ConfigurationSource } from "../lib/api";

const configurationSourceLabels: Record<ConfigurationSource, string> = {
  pydantic_default: "Pydantic-standaardwaarde",
  initialization: "Initialisatie van de applicatie",
  process_environment: "Procesomgeving",
  dotenv: ".env-bestand",
  secrets_file: "Geheimenmap",
  runtime_update: "Update in het geheugen",
  operator_override: "Operator-overschrijving",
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
  if (typeof rules.minimum === "number") bounds.push(`minstens ${rules.minimum}`);
  if (typeof rules.exclusiveMinimum === "number") bounds.push(`groter dan ${rules.exclusiveMinimum}`);
  if (typeof rules.maximum === "number") bounds.push(`hoogstens ${rules.maximum}`);
  if (typeof rules.exclusiveMaximum === "number") bounds.push(`kleiner dan ${rules.exclusiveMaximum}`);
  if (typeof rules.maxLength === "number") bounds.push(`niet meer dan ${rules.maxLength} tekens`);

  const parts = bounds.length ? [`Toegestaan: ${bounds.join(" en ")}.`] : [];
  if (typeof rules.less_than_setting === "string") {
    const related = settings.find((candidate) => candidate.key === rules.less_than_setting);
    const name = related?.display_name || rules.less_than_setting.replaceAll("_", " ");
    parts.push(`Moet kleiner zijn dan ${name}.`);
  }
  return parts.length ? parts.join(" ") : null;
}
