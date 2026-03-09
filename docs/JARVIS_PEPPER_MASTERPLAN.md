# Jarvis x Pepper Pots Masterplan

Stand: 2026-03-06

## Zielbild
Jarvis soll den Nutzerwillen aus natürlicher Sprache probabilistisch ableiten, sicher entscheiden und bei hoher Sicherheit autonom handeln. Bei Unsicherheit oder hohem Risiko fragt Jarvis nach.

## Leitprinzipien
- Safety first: Keine stillen High-Risk-Aktionen.
- Erklärbarkeit: Jede Entscheidung ist begründet und auditierbar.
- Lernfähigkeit: Korrekturen des Nutzers fließen direkt in künftige Entscheidungen ein.
- Proaktivität: Jarvis bietet sinnvolle nächste Schritte statt nur Befehle auszuführen.

## Phasenplan

### Phase 1: Autonomy Core v1
- [x] Entscheidungsmatrix finalisieren: `confidence`, `risk`, `policy`, `approval_tier`
- [x] Einheitliches Ergebnisobjekt inkl. `decision_reason` und `needs_clarification`
- [x] Rückfrage-Generator für unklare Intents
- [x] API/Router-Integration für transparente Entscheidungsdetails
- [x] Testabdeckung (Unit + API)

Definition of Done:
- Für jede Aktion ist deterministisch klar: `auto_execute` vs `ask` vs `deny`.
- Entscheidung ist im Response und im Audit nachvollziehbar.

### Phase 2: Persönliches Lernmodell
- [x] Korrektur-Events modellieren (z. B. "nicht so", "ja genau so")
- [x] Präferenz-Feature-Store erweitern (Zeitfenster, Stil, Risiko, Kommunikationsform)
- [x] Online-Update der Präferenzen nach bestätigten/abgelehnten Aktionen
- [x] Lerngewichtung mit zeitlichem Decay
- [x] Tests für Lernschleifen und Regressionsschutz

Definition of Done:
- Wiederkehrende Präferenzen verbessern messbar die Auto-Entscheidungen.

### Phase 3: Proaktive Assistenz (Pepper-Layer)
- [x] Kontextsignale bündeln (Kalender, Tasks, Mail, Ort, Weltzustand)
- [x] Vorschlags-Engine mit Nutzenbegründung ("warum jetzt")
- [x] Priorisierung und Drosselung (kein Spam)
- [x] Unsicherheitsdialoge mit 1-Frage-Klärung
- [x] Tests für Tagesablauf-Szenarien

Definition of Done:
- Jarvis erstellt im Tagesbetrieb hilfreiche, nicht aufdringliche Vorschläge.

### Phase 4: Produktive Aktionen & Governance
- [x] Approval-Tiers vereinheitlichen (`auto`, `confirm`, `2fa`)
- [x] Idempotenz-Keys für externe Aktionen
- [x] Retry/Backoff + Dead-Letter-Handling
- [x] Undo-/Rollback-Hooks wo technisch möglich
- [x] Compliance-Audit-Logging vervollständigen

Definition of Done:
- Externe Aktionen sind robust, nachvollziehbar und sicher rückverfolgbar.

### Phase 5: Qualität, Sicherheit, Betrieb
- [x] End-to-End Goldens für Kernroutinen
- [x] Adversarial/Red-Team-Suite (Injection, Prompt-Hijack, Data Exfiltration)
- [x] KPI-Set: Fehlaktionen, unn�tige R�ckfragen, Zeitgewinn, Nutzungsrate
- [x] Runtime-Monitoring + Alerting
- [x] Release-Gates f�r produktive Aktivierung

Definition of Done:
- Klare Freigabekriterien für "autonom produktiv".

## Ausführungsmodus
- Jede abgeschlossene Teilaufgabe wird in diesem Dokument abgehakt.
- Nach jeder Umsetzung: Tests ausführen, Ergebnis dokumentieren, nächsten Punkt starten.


## Phase 6: Adaptive Implicit Policy Tuning
- [x] Klarifikationssignale als Bias in implizite Entscheidungen integriert
- [x] Safe Auto -> Ask Uebergang (daptive_ask) bei hoher Ambiguitaet
- [x] Hysterese fuer Ask -> Auto Ruecknahme bei stabil positivem Pattern-Trackrecord
- [x] Policy-Hit-Telemetrie erweitert (daptive_forced_ask)
- [x] Diagnostics um Bias-/Policy-KPIs erweitert (inkl. 24h Zaehler)
- [x] Feature-Flag + ENV-Schwellen fuer Betriebs-Tuning dokumentiert

Definition of Done:
- Adaptive Policy ist kontrollierbar, beobachtbar und regressionssicher.
