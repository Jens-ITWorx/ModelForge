import { ArrowRight, ShieldCheck } from "lucide-react";

import { advancedNavigation, type RouteKey } from "../navigation";

const sections: Array<{ title: string; description: string; routes: RouteKey[] }> = [
  { title: "Uitvoering & capaciteit", description: "Routes, runtimes, hardware en de waarneming van de lokale uitvoering.", routes: ["capabilities", "runtime", "nodes", "operations"] },
  { title: "Modelwijzigingen", description: "Kandidaten veilig onderzoeken, vergelijken, activeren en zo nodig terugzetten.", routes: ["lab", "evaluation", "recommendations", "lifecycle", "migrations"] },
  { title: "Platformzorg", description: "Herstelbaarheid en technische instellingen, met hun bestaande beveiligingen.", routes: ["recovery", "configuration"] },
  { title: "Portfoliobronnen", description: "Repositoryclassificatie, runtimewaarnemingen en projectkoppelingen uit de broninventaris.", routes: ["portfolio"] },
];

/**
 * The index of the technical modules. The page title lives in the status strip; this page only
 * groups the modules, in the same numbered, hairline language as the overview.
 */
export function AdvancedHub({ onNavigate }: { onNavigate: (route: RouteKey) => void }) {
  return <div className="advanced-hub">
    <p className="advanced-note"><ShieldCheck size={15} aria-hidden="true" />Voor platformbeheer, probleemoplossing en gecontroleerde modelwijzigingen. Dagelijks modelbeheer gebeurt in Projecten en Modellen; garanties, bewijs en rollback blijven overal actief.</p>
    {sections.map((section, index) => <section className="advanced-section forge-section" key={section.title} aria-labelledby={`advanced-${index}`}>
      <header className="section-head"><div className="section-title"><h2 id={`advanced-${index}`}>{section.title}</h2><p className="section-meta">{section.description}</p></div></header>
      <ul className="advanced-hub-list">
        {section.routes.map((route) => advancedNavigation.find((item) => item.key === route)).filter((item): item is typeof advancedNavigation[number] => Boolean(item)).map((item) => {
          const Icon = item.icon;
          return <li key={item.key}><button type="button" className="advanced-hub-row" onClick={() => onNavigate(item.key)}>
            <Icon size={16} aria-hidden="true" />
            <span><strong>{item.label}</strong><small>{item.shortDescription}</small></span>
            <ArrowRight size={14} aria-hidden="true" />
          </button></li>;
        })}
      </ul>
    </section>)}
  </div>;
}
