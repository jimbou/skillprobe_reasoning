

## 1. Inputs and setup

You start with:

* a coding skill (K),
* an initial test case ((x_0, E_0)), where (x) is the prompt and (E) is the environment,
* a Dockerized execution setup so runs are reproducible,
* task-specific final checks such as compile, lint, tests, or contract checks.

This keeps the same execution backbone as the current proposal. 

## 2. Execute one concrete run

Run the skill on ((x,E)).
From that run, record only the observables you now want to keep:

* the reasoning trace,
* the tool calls,
* the tool outputs / observations,
* the environment differences after each step,
* the final artifact and whether final checks pass.

So a run becomes a sequence

[
\tau = (u_1,u_2,\dots,u_T)
]

where each local step (u_t) contains the reasoning fragment, tool action, observed result, and environment delta.

This is important: you are no longer trying to maintain an external hand-designed abstract state at runtime. You just log the observable trajectory.

## 3. Turn each prefix into a controlled NL summary

For every prefix (\tau_{\le t}), produce a **prefix summary**

[
\sigma_t = \mathcal{S}(\tau_{\le t})
]

where (\mathcal{S}) is an LLM prompt that summarizes, in controlled NL:

* what the agent was trying to determine at this point,
* what it concluded,
* what evidence led to that conclusion,
* what action it decided to take next,
* and, if identifiable, what properties of the prompt/environment caused that reasoning.

So the summary is not arbitrary prose. It is still NL, but it is generated under a fixed schema.

A good template is:

> At this point, the agent is trying to determine ___.
> Based on ___, it concludes ___.
> Therefore it decides to ___.
> This reasoning appears to depend on ___ about the prompt/environment.

That gives you a sequence

[
(\sigma_1,\sigma_2,\dots,\sigma_T)
]

which is the semantic artifact of the run.

## 4. Build the summary tree

The tree contains only summary nodes.

A node at depth (t) represents an equivalence class of summaries that correspond to the same local decision pattern.

When a new run arrives, compare its prefix summaries against the existing tree depth by depth.

At depth (t):

* if (\sigma_t) is equivalent to an existing child under the current prefix, merge into that node;
* otherwise create a new child.

So unlike the original version, you do not maintain:

* explicit abstract states (S),
* explicit guards (\phi),
* explicit transitions ((S,\phi,o,S')).

Instead, the tree itself is:

[
\mathcal{T} = \text{tree of prefix-summary equivalence classes}
]

This is the main simplification.

## 5. Define equivalence locally, not globally

For two summaries (\sigma_i,\sigma_j), equivalence should mean:

1. they express the same local decision,
2. they rely on behaviorally comparable evidence,
3. they imply the same continuation up to harmless variation.

So define

[
\sigma_i \equiv \sigma_j
]

iff they are:

* **decision-equivalent**,
* **evidence-equivalent**,
* **continuation-equivalent**.

This is checked using both the NL summaries and their local observable context, not the text alone.

So really the compared object is

[
\Sigma_t = (\sigma_t,\Gamma_t)
]

where (\Gamma_t) is the supporting local trace context: tool calls, outputs, env diffs, maybe the raw reasoning span.

That avoids both extremes:

* not fully symbolic and lossy,
* not raw-text similarity either.

## 6. Mark frontier nodes for exploration

Once you have a tree built from observed runs, choose a node to explore further.

Good frontier nodes are ones that are:

* frequent but lead to failures,
* underexplored,
* near a correctness violation,
* or associated with a narrow set of prompt/environment triggers.

This replaces the original “select a branch and mutate a guard” story with a summary-tree version.

## 7. Form a branch hypothesis as an alternative summary

Suppose a run followed summaries

[
\sigma_1,\sigma_2,\dots,\sigma_{k-1},\sigma_k,\dots
]

and you want to explore a new branch at depth (k).

You keep the prefix fixed up to equivalence, and hypothesize an alternative summary

[
\hat{\sigma}_k \not\equiv \sigma_k
]

that is still plausible after the same preceding reasoning.

This alternative can come from:

* negating the original conclusion,
* changing the inferred cause,
* reusing a sibling summary seen under another run,
* or asking the LLM to propose a plausible alternative decision compatible with the preserved prefix.

This is the summary-level analogue of your old branch hypothesis step. 

## 8. Concolic goal: preserve prefix, flip one summary

This is the clean heart of the method.

Generate a new test case ((x',E')) such that:

[
\mathcal{S}(\tau_{\le i}(x',E')) \equiv \sigma_i \quad \forall i<k
]

but at the target node,

[
\mathcal{S}(\tau_{\le k}(x',E')) \equiv \hat{\sigma}_k
]

So the new test should preserve the earlier reasoning path, then force divergence at the chosen summary node.

That is the natural-language concolic objective.

In words:

**keep the same reasoning prefix, then make the agent reason differently at one chosen point.**

## 9. Synthesize the new test case

To achieve that, use an LLM-guided test generator that proposes changes to:

* the prompt,
* the environment,
* or both.

The generator is given:

* the preserved prefix summaries,
* the target alternative summary,
* the local evidence context around the target node,
* and the constraints that earlier summaries should still hold.

So the generator is not just asked for “a new hard case.”
It is asked for a case that satisfies a prefix-preservation constraint and a target-divergence constraint.

In practice, it can propose:

* prompt mutations,
* file presence/absence changes,
* repository structure changes,
* test input differences,
* dependency/version differences,
* tool-output perturbations if the environment allows.

The environment part is realized through Docker initialization scripts, just like in the current draft. 

## 10. Re-execute and validate the branch

Run the skill again on the synthesized ((x',E')).

Then check:

1. did the early summaries stay equivalent to the intended prefix?
2. did the target summary actually flip to (\hat{\sigma}_k) or at least diverge from (\sigma_k)?
3. what final artifact was produced?
4. did it pass or fail the correctness checks?

If the prefix was not preserved, the test is invalid for that branch target.
If the prefix was preserved and the divergence occurred, you have successfully explored a new branch.

## 11. Insert the new run back into the tree

From the new run:

* compute new summaries,
* align them against the tree,
* merge equivalent nodes,
* create new branches where necessary,
* attach outcomes and failure labels.

So the tree grows iteratively as a compressed map of observed reasoning behaviors.

## 12. Evaluate at two levels

You now have two kinds of output:

### Structural exploration output

This measures how much of the reasoning space you explored:

* summary-tree coverage,
* number of unique summary nodes,
* number of unique divergences discovered,
* depth reached,
* number of successful prefix-preserving flips.

### Final behavioral output

This measures whether the exploration actually finds important problems:

* invalid artifact rate,
* unique failures,
* failures per token / per run,
* documentation/contract violations,
* success at generating meaningful behavioral diversity.

This preserves the layered correctness spirit of the current draft while changing the structural abstraction. 

---

# The whole process in one compact pipeline

I would write it like this:

[
(x,E)
;\to;
\text{execute}
;\to;
\tau
;\to;
(\sigma_1,\dots,\sigma_T)
;\to;
\text{merge into summary tree}
;\to;
\text{choose frontier node }k
;\to;
\hat{\sigma}_k
;\to;
\text{synthesize }(x',E')
\text{ s.t. prefix preserved, node }k\text{ flips}
;\to;
\text{re-execute}
;\to;
\text{validate + update tree}
]

That is the cleanest end-to-end story.

---

# What the method section should probably be called

I would organize it as:

## 2. Method

### 2.1 Observable execution trace

What gets recorded from a run.

### 2.2 Prefix reasoning summaries

How controlled NL summaries are generated from execution prefixes.

### 2.3 Summary equivalence

How two summaries are judged equivalent using decision, evidence, and continuation.

### 2.4 Summary tree construction

How runs are merged into a tree of summary-equivalence classes.

### 2.5 Branch hypothesis generation

How alternative summaries are proposed at a target node.

### 2.6 Summary-guided concolic test synthesis

How prompt/environment mutations are generated to preserve a prefix and flip one summary.

### 2.7 Re-execution and validation

How branch success is checked and how final artifacts are evaluated.

### 2.8 Iterative exploration loop

How the tree is expanded over time.

---

# The one-sentence formulation

If you want the most polished single-sentence version:

> SkillProbe models a coding-agent execution as a sequence of controlled natural-language prefix summaries grounded in observable trace evidence, organizes executions into a tree of summary-equivalence classes, and performs concolic exploration by synthesizing new prompt-environment pairs that preserve an observed reasoning prefix while forcing divergence at a chosen summary node.
