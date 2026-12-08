import { ArrowRight, ShieldCheck } from "lucide-react";

import { advancedNavigation, type RouteKey } from "../navigation";

const sections: Array<{ title: string; description: string; routes: RouteKey[] }> = [
  { title: "Uitvoering & capaciteit", description: "Routes, runtimes, hardware en observatie van de lokale uitvoering.", routes: ["capabilities", "runtime", "nodes", "operations"] },
  { title: "Modelwijzigingen", description: "Kandidaten veilig onderzoeken, vergelijken, activeren en zo nodig terugzetten.", routes: ["lab", "evaluation", "recommendations", "lifecycle", "migrations"] },
  { title: "Platformzorg", description: "Herstelbaarheid en technische instellingen met hun bestaande safeguards.", routes: ["recovery", "configuration"] },
  { title: "Portfoliobronnen", description: "Repositoryclassificatie, runtimewaarnemingen en projectkoppelingen uit de geregistreerde broninventaris.", routes: ["portfolio"] },
];

export function AdvancedHub({ onNavigate }: { onNavigate: (route: RouteKey) => void }) {
  return <div className="advanced-hub">
    <section className="page-intro advanced-intro">
      <div>
        <span className="eyebrow">GEAVANCEERD</span>
        <h1>Technisch beheer</h1>
        <p>Deze functies zijn bedoeld voor platformbeheer, troubleshooting en gecontroleerde modelwijzigingen. Voor dagelijks modelbeheer kun je vanuit Projecten en Modellen werken.</p>
      </div>
      <div className="advanced-safety-note"><ShieldCheck size={18} /><span>Technische garanties, bewijs en rollback blijven actief, ook wanneer je vanuit de eenvoudige projectflow werkt.</span></div>
    </section>
    {sections.map((section) => <section className="advanced-section" key={section.title} aria-label={section.title}>
      <header><span className="eyebrow">GEAVANCEERD</span><h2>{section.title}</h2><p>{section.description}</p></header>
      <div className="advanced-hub-grid">
        {section.routes.map((route) => advancedNavigation.find((item) => item.key === route)).filter((item): item is typeof advancedNavigation[number] => Boolean(item)).map((item) => {
          const Icon = item.icon;
          return <button key={item.key} className="advanced-hub-card" onClick={() => onNavigate(item.key)}>
            <span className="advanced-hub-icon"><Icon size={19} /></span>
            <span className="advanced-hub-copy"><strong>{item.label}</strong><small>{item.shortDescription}</small></span>
            <ArrowRight size={16} aria-hidden="true" />
          </button>;
        })}
      </div>
    </section>)}
  </div>;
}
