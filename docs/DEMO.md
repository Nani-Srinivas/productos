# Demo walkthrough

Use a fresh workspace. Everything below uses the bundled fictional company: 60 customers, 196 feedback records, 74 tickets, product events, engineering issues and market notes. It includes planted duplicates, a prompt-injection record, and a funnel with an unusually large drop.

1. **Load the data.** Overview → *Load fictional demo data*.
2. **Browse signals.** Signal Intelligence → search "dashboard". Open a signal to see its evidence record. Filter quality to *flagged* to see the injection attempt. It is quarantined and never reaches an agent as an instruction.
3. **Investigate.** Overview → ask *Why are new users dropping off during onboarding?* Watch Agent Activity: the plan, four specialists, the tool calls with their permission levels, and the gate. Read "What this investigation could not establish". Market intelligence reports partial because no approved source matched.
3b. **Watch it replay.** On the investigation page, open **Replay the run** (or click *Watch how it works* on Overview). An animation shows the request going to the worker, the orchestrator's plan, the four specialists working in parallel with their tool calls, the gate, and the result. It is built from the stored timestamps and tool calls, time is scaled by one factor that the page states, and you can pause, scrub, change speed and click any agent or tool call.
4. **Open the opportunity.** Each statement carries citation chips. Click one to read the customer's words and see what else depends on that evidence. Check *What argues against it*, and *Why it ranks here*.
5. **Change the scoring.** Adjust scoring → move *Strategic alignment*. The factor is labelled manual and the rank updates. Then try Settings → Scoring with weights that don't total 1.00.
6. **Decide.** Make a decision → Accept, with a rationale.
7. **Draft and review an experiment.** Draft an experiment, wait for *awaiting review*, edit the baseline and watch the sample size change. Approve the plan. Nothing has been sent yet.
8. **Approve the external write.** Experiments → Approvals → Review. The payload shown is exactly what will be sent. Approve and send. The experiment moves to *running* and shows the created issue key.
9. **Check a claim.** Ask *70% of customers asked for a mobile app. Is that true?* The claim check reports the true count of unique customers, and a verdict.
10. **Evaluate.** Evaluation & Quality → Run benchmark.
11. **Audit.** Settings & Governance → Audit log. Filter by `approval`.
