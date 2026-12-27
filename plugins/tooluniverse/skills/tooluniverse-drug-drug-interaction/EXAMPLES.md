# Drug-Drug Interaction Examples

Each quotation below was copied from a report that `ddi_pipeline.py` wrote in
December 2026. Labels change: run the pair again and quote what you get.

## 1. The partner is named: tizanidine + ciprofloxacin

> 4.2 Tizanidine Concomitant administration with tizanidine is contraindicated [see Drug Interactions (7) ].
>
> -- FDA label for ciprofloxacin (ciprofloxacin), Contraindications

> In a pharmacokinetic study, tizanidine serum concentration was significantly increased (Cmax 7-fold, AUC 10-fold) when the drug was given concomitantly with ciprofloxacin.
>
> -- FDA label for tizanidine (TIZANIDINE HYDROCHLORIDE), Warnings

**Answer:** "Contraindicated. The ciprofloxacin label says so in its
Contraindications section, and the tizanidine label gives the size of the effect:
AUC 10-fold." Both statements are quotations with their source.

## 2. Only the class is named: sildenafil + nitroglycerin

> ... • Concomitant use of organic nitrates in any form, either regularly or intermittently, because of the greater risk of hypotension ...
>
> -- FDA label for sildenafil (Sildenafil), Contraindications; class: Organic nitrates (RxClass, ATCPROD)

**Check:** the sentence does not name nitroglycerin. RxClass lists it under
organic nitrates, so the sentence applies. The nitroglycerin label confirms it by
name:

> 4 CONTRAINDICATIONS • Use of phosphodiesterase type 5 (PDE-5) inhibitors, such as avanafil, sildenafil, tadalafil, or vardenafil, or soluble guanylate cyclase (sGC) stimulators. ( 4.1 , 7.1 )
>
> -- FDA label for nitroglycerin (NITROGLYCERIN), Contraindications

## 3. The sentence is about another member of the class: lovastatin + gemfibrozil

> Drug Interactions ( A) HMG-CoA Reductase Inhibitors: The concomitant administration of gemfibrozil with simvastatin is contraindicated (see CONTRAINDICATIONS and WARNINGS ).
>
> -- FDA label for gemfibrozil (Gemfibrozil), Drug Interactions; class: HMG CoA reductase inhibitors (RxClass, ATCPROD)

**Check:** that is said of simvastatin. It is no statement on lovastatin, although
lovastatin is an HMG-CoA reductase inhibitor too. What the lovastatin label says:

> Gemfibrozil: The combined use of lovastatin with gemfibrozil should be avoided.
>
> -- FDA label for lovastatin (Lovastatin), Warnings

**Answer:** "The lovastatin label says the combination should be avoided." Not
"contraindicated": no source read uses that word for this pair.

## 4. An open question: finerenone + posaconazole

> Who are receiving concomitant treatment with strong CYP3A4 inhibitors [see Drug Interactions (7.1) ].
>
> -- FDA label for finerenone (Kerendia), Contraindications

RxClass does not list posaconazole as an inhibitor. Its own label does:

> 7.2 Effects of Posaconazole on Other Drugs Posaconazole is a strong CYP3A4 inhibitor.
>
> -- FDA label for posaconazole, on posaconazole itself

**Answer:** quote both sentences. Together they say that the combination is
contraindicated; neither says it alone.

## 5. An allergy is not an interaction: azithromycin + erythromycin

> 4.1 Hypersensitivity Azithromycin is contraindicated in patients with known hypersensitivity to azithromycin, erythromycin, any macrolide or ketolide drug.
>
> -- FDA label for azithromycin (azithromycin), Contraindications

**Check:** the section is Contraindications and the partner is named, yet the
sentence is about patients who are allergic to either drug. It says nothing on
taking the two together.

## 6. A denial: citalopram + pimozide

> Racemic citalopram did not alter the mean AUC or C max of pimozide.
>
> -- FDA label for pimozide (Pimozide), Drug Interactions

The citalopram label contraindicates the combination for another reason:

> 4 CONTRAINDICATIONS Citalopram tablets are contraindicated in patients: taking, or within 14 days of stopping, MAOIs (including MAOIs such as linezolid or intravenous methylene blue) because of an increased risk of serotonin syndrome [see Warnings and Precautions (5.3) , Drug Interactions (7) ] . taking pimozide because of risk of QT prolongation [see Drug Interactions (7) ] . with known hypersensitivity to citalopram or any of the inactive ingredients in citalopram tablets.
>
> -- FDA label for citalopram (Citalopram), Contraindications

**Answer:** quote both. One sentence that denies a change in concentration does
not cancel a contraindication.

## 7. Nothing found: omeprazole + ascorbic acid

No sentence names the pair or a class RxClass gives for either drug. What is left
are open questions on CYP2C19 and CYP3A4 in the omeprazole label. **Answer:** "DrugBank and the
labels read have no statement on this pair. That is not a finding of safety." Do not
write "no interaction", "safe" or a grade.

## Several drugs

Run `ddi_pipeline.py` once per pair (five drugs are ten pairs) and list the pairs
by what their sources say, not by a score. Name every pair whose report starts
with INCOMPLETE.
