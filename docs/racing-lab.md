# Hippos winner study · 21 December 2026

**The network is the stronger winner predictor.** The six-way network beat deeper CatBoost by 246 winners during development, 127 on the later 9,552 races and 1,885 in a rolling replay of 88,658 races. Its lead repeated in every calendar year of the replay. These comparisons overlap and cannot be added together.

The locked combination picked 4,123 winners, or 501 more than the refitted current recipe. Its 16-win lead over the six-way network disappeared in a repeat fit after a numerical correction. I would prioritize the single six-way network for a prospective comparison and keep the locked combination as a second challenger. The closing favourite still won more often than either on the same priced races. Combining final prices with the model beat the favourite in this simulation. We have yet to test genuinely early odds. The live predictor remains unchanged.

Open the [local Finnish report](../data/racing-lab/report.html) for charts, years, comparisons and filters. It contains aggregates only. The [30 frozen racecards](../data/racing-lab/cards.html) are private. Both files work offline on the research PC.

## The later test

| Method | Winners in all 9,552 | Accuracy | Accuracy on 7,639 priced races | Log loss on priced races |
| --- | ---: | ---: | ---: | ---: |
| Current CatBoost recipe | 3,622 | 37.92% | 36.30% | 1.7868 |
| Same settings with wider inputs | 3,988 | 41.75% | 40.23% | 1.6897 |
| Deeper CatBoost | 3,980 | 41.67% | 40.28% | 1.6794 |
| LightGBM | 4,006 | 41.94% | 40.36% | 1.6688 |
| Portable 442-input network | 4,032 | 42.21% | 40.58% | 1.6584 |
| Small 364-input network | 4,072 | 42.63% | 41.01% | 1.6459 |
| Single 1,133-input network | 4,067 | 42.58% | 40.96% | 1.6391 |
| Six-way network | 4,107 | 43.00% | 41.28% | 1.6331 |
| Four networks averaged | 4,104 | 42.96% | 41.33% | 1.6272 |
| **Locked combination with LightGBM** | **4,123** | **43.16%** | **41.54%** | **1.6266** |
| Closing favourite | — | — | 43.00% | 1.6365 |

- The six-way network gained 127 winners over the deeper CatBoost (+1.33 percentage points, paired-day 95% interval +0.63 to +2.02). It gained 119 over the wider 300-tree CatBoost, which did slightly better than the deeper version here (+1.25 points, +0.51 to +2.01). Against the deeper version there were 3,492 correct for both, 615 network only, 488 CatBoost only and 4,957 neither.
- The combination gained 5.24 points over the current recipe (+4.40 to +6.10). Its gain over the six-way network was just 16 winners, +0.17 points (−0.21 to +0.56). The six-way network is a credible simpler option. Adding CatBoost to that network produced 4,114. A three-source mixture with the selected networks and LightGBM gave the extra CatBoost zero weight.
- The 1,913 fields missing one or more odds include 1,309 pony races and 601 local races. The new model picked 950 winners in these fields (49.66%). All 7,639 priced fields were TOTO races. Comparing 43.16% across all races to 43.00% in priced races would be misleading.
- Among the 283 matching pre-race and final cards over 33 days, the current and new recipes both found 118 winners. Of those, 91 were shared and 27 were unique to each. The 95% interval for the difference was −4.35 to +4.22 points. Among the 247 with odds, the model found 104 and the favourite 107. These are recalculated forecasts and evidence about lineups. They do not prove that the challenger would have delivered the wider historical gain in production.

### Sensitivity to retraining

A reimplementation check found one tiny floating-point remainder crossing a tree boundary in the trainer's trailing 30-day history. When the last priced start left a rolling window, repeatedly adding and subtracting fractions could leave a value very close to zero. A tree can split such values into separate groups. A Linux recomputation originally differed by as much as 0.00149 in win probability on the 30 open fields.

The local research builder now resets the rolling sum to zero when its count becomes zero. The same rule applies to strength after the last start leaves a window. None of the underlying race or price records changed. I recomputed the affected groups on Windows and Linux. The two corrected versions agreed on every row. The largest numerical change from the original was less than 0.000000000000005. The inputs to the network after scaling were exactly unchanged on all three training horizons. The original weights now reproduce the individual forecasts across platforms to within one millionth in probability.

Refitting the trees on the corrected values gives a different result from scoring existing weights. The corrected combination had **4,101** wins (42.93%) versus the original **4,123**. The pick changed in 157 fields. The original top pick won 55 of them and the new pick 33. The mean log loss changed from 1.55752 to 1.55761. On complete price books the count moved from 3,173 to 3,155. The refitted combination trailed the six-way network by six winners, −0.06 points (−0.44 to +0.35). The standalone deeper CatBoost moved from 3,980 to 3,974. The original locked result and the 30 forecasts issued before racing remain unchanged. A separate refit using all 89,158 races changed one of those 30 picks. Its Windows and Linux evaluations agreed on the ordering of all 318 runners.

### Did the network win by chance on one initialization?

I repeated the later comparison using three initializations per family. The six-way network uses seeds 89, 551 and 201. The tree families use 42, 551 and 201. In the combination only the LightGBM seed varies. The four saved networks stay fixed and the mixing coefficients are re-estimated on 2022–24. All columns use the corrected data. Results below include the matching original network fit, since its normalized inputs did not change. This measures sensitivity, with no new selection on the test races.

| Correct winners out of 9,552 | Run 1 | Run 2 | Run 3 | Mean winners | Mean accuracy | Mean log loss |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Six-way network | 4,107 | 4,090 | 4,118 | 4,105.0 | 42.98% | 1.56310 |
| Deeper CatBoost | 3,974 | 3,990 | 4,001 | 3,988.3 | 41.75% | 1.61052 |
| LightGBM | 4,029 | 4,012 | 4,006 | 4,015.7 | 42.04% | 1.59795 |
| Combination | 4,101 | 4,098 | 4,101 | 4,100.0 | 42.92% | 1.55759 |

- The network's weakest run beat CatBoost's best by 89. On average it added 116.7 winners (+1.22 percentage points, paired-day 95% interval +0.66 to +1.79). On 7,639 fully priced races it added 79 (+1.03 points, +0.39 to +1.69).
- The combination averaged five fewer winners than the six-way network (−0.05 points, −0.34 to +0.24). Its log loss was better by 0.00551 (improvement interval 0.00400 to 0.00704). If the sole aim is ranking one winner, this does not justify adding a tree training service. If probability quality across the whole field also matters, keep testing both.
- The paired intervals use the per-race mean of the three differences and resample complete days. These remain 9,552 races. A different question is what happens if one averages the three sets of scores before selecting a runner. That gave 4,110 for the network and 3,996 for deeper CatBoost. No extra forecasts were added to the locked model.

### How the market compares

On complete books, the current model found 2,773 winners, the combination 3,173 and the favourite 3,284.5 after ties. The model trailed the favourite by 1.46 points (−2.40 to −0.54). The model's log loss was slightly lower (difference −0.0099, interval −0.0207 to +0.0007). After fitting a scale to historical odds, market log loss was 1.6278. The market had a **better** full-field Brier score, 0.7177 vs 0.7221. The probability measures give different answers. None changes the priority of correct winners.

The strongest historical test combined the model's win score, the log of normalized implied probabilities and the network's estimate of how the public would price the field. Its fitted coefficients were about +0.950, +0.770 and −0.605, followed by normalization within the race. The negative term reduces double counting of information shared by the model and bettors. These coefficients multiply scores. Earlier forecasts determined their values.

| Retrospective method | Winners in 7,639 | Accuracy | Log loss |
| --- | ---: | ---: | ---: |
| Final odds alone | 3,284.5 | 43.00% | 1.6365 |
| Simple fitted mixture | 3,297 | 43.16% | 1.5904 |
| Mixture adjusting for shared information | 3,344 | 43.78% | 1.5772 |

This last gain was 0.78 points (+0.16 to +1.42). The adjusted combination led in 2025 and 2026 separately. **It requires closing prices**, so it is only a reason to test earlier snapshots. The selected forecast has no access to this race's prices. In a separate controlled network on priced races, removing prior price data gave 3,046 hits. Adding historical support gave 3,075. Also teaching that network to estimate the public's view gave 3,066, with a lower log loss. The effect of teaching a network the market depends on the recipe.

### Where predictions differ

Excluding 16 races with tied favourites leaves 7,623 comparisons. The two picked the same horse 5,385 times. Both got 2,582 right. The model alone got 583, the favourite alone 697 and neither got 3,761. When the odds implied an advantage of at least 20 percentage points for the favourite over the model's choice, the favourite won 195 of 487 and the model's choice won 108. Conversely, when the model gave its pick a lead of at least 20 points over the favourite, its pick won 152 of 439 and the favourite 129. These are diagnostic slices, not a rule selected for future races.

Among the 4,458 model misses in these 7,623 races, 1,265 picks galloped and 587 were disqualified. The events overlap. Either occurred on 1,275 misses (28.6%). The model still correctly picked 111 horses that galloped. In 672 misses the actual winner had under a 5% model probability. Of 1,927 picks with at least a 50% chance, 755 lost and 211 of the losing picks broke gait. Predicted gallop risk separated the lowest and highest fifths of runners (5.6% vs 61.0% observed), as did disqualification risk (2.2% vs 25.4%). The estimated first leader matched the opening reference in 48.18% of 9,257 fields.

### Top three

These rows use the **same 7,613 strict podiums with prices**, ordering candidates by their win score.

| Question | Current recipe | Selected model | Closing odds |
| --- | ---: | ---: | ---: |
| Did the first pick place in the top three? | 65.30% | 70.04% | 70.68% |
| Did our three contain the winner? | 69.63% | 76.03% | 76.51% |
| All three in any order | 9.84% | 12.23% | 11.83% |
| All three in the exact order | 2.88% | 3.63% | 3.58% |
| Average number shared with the actual podium | 1.617 | 1.720 | 1.709 |

A dedicated place calculation estimates first, then second and third without replacement. Summing over possible orders gives each horse's chance of making the podium. Selecting the three highest inclusion probabilities found the entire set in **12.53%**, 0.70 points above the market (−0.06 to +1.45). Selecting the most probable exact order hit **4.05%**. The podium improvements are small. Across all 9,413 strict podiums, including unpriced fields, the selected win-score ordering put the top pick on the podium 72.09% of the time and included the winner in the top three 77.86% of the time.

## What was measured

The goal is to select one winner per race. Putting the actual winner first takes priority, with the mean negative log probability of the actual winner (log loss, lower is better) and stability across years as checks. A model that calls a winner at 1% takes a much larger penalty than one that put it at 25%. A lower log loss can be useful even when it fails to change which horse ranks first.

The 20 December 2026 capture contains **99,628 fields** starting 13 March 2009, including 33 future cards. The unit is a race with both a race listing and a runner list from a visible, uncancelled meeting. Races without either list and superseded database versions fall outside this count. There are 89,158 eligible completed races and 910,934 active starts for 36,504 horses, 6,961 drivers and 9,682 trainers. The minimized extract excluded names, free text, source IDs, media and private Veikkaus observations. The raw Hippos archive supplies historical `voittajakerroin` values.

- 10,211 fields were outside supported race types. A further 64 had no settled status, 60 failed field checks, 134 lacked a unique winner and one had an unknown placing. These exclusions already include the 33 future cards. The four accepted race categories are TOTO, LOUNAS, PAIKALLIS and PONI, with a known breed, a supported starting method and a known monté flag. Qualification and teaching results can inform later form but never count as a race for a winner prediction. Scratched horses are excluded. There are 88,270 unambiguous podiums, 74,072 complete price books and 73,727 with both.
- The current CatBoost recipe is refitted on each matching training period. Recorded website forecasts have different data cutoffs and are shown separately in the report. An incomplete price book is left out of the market comparison only. Where the shortest odds tie, each favourite gets an equal fraction of a pick. The tables of disagreements use unique picks only. Probability comparisons use reciprocal prices normalized to sum to one per race.
- Models trained through 2021 saw 63,363 races. The development period was 2022–24 with 16,243 races. For ensemble selection, weights fitted to 2022 forecasts were scored in 2023, then weights fitted to 2022–23 in 2024. The combination was locked before scoring the later comparison. The first three years of forecasts set the final calibration. The final base models for testing trained through 2024 on 79,606 races.
- The later test spans 2025 through 20 December 2026, 9,552 races and 91,163 runners. There were 7,639 complete price books and 7,613 strict podiums with prices. The chosen recipe was frozen for this comparison. Earlier baseline, pedigree, equipment and weather research had already examined recent archive data. Treat these results as retrospective. There is no fresh season of live outcomes for this recipe.
- Differences use the same races on both sides. Percentile intervals resample complete race days with replacement, keeping the paired winners and race counts together (4,000 draws for winners, 2,500 for podiums). This captures dependence within a day. It does not account for every repeated horse, later corrections or selecting from many development experiments. These estimates measure predictive quality. They do not measure betting returns.

### Guarding against hindsight

Historical form is updated only after the whole racing date, even for an earlier start on the same day. Form records distinguish breed and monté, with transfers between disciplines kept as separate inputs. No future starts or raw identity numbers enter the selected network. Scaling and category rules use earlier rows. Winner, place, early leader, gallop, disqualification and market support are **training targets** on already completed races. A runner's earlier prices can also be inputs. Raw prices for the field being scored are reserved for later comparison. The experimental combination with that race's closing prices is shown separately.

I rebuilt the inputs for 11 May 2024 after 75,811 races, erasing the entire day's results, odds, split times, weather and equipment. All 40 tested groups (1,200 columns including all 1,133 primary inputs) agreed for all 410 starters across 51 fields. Every one of the 3,578 pointers to earlier starts preceded the day. Adding the 30 unlabelled preview cards preserved the historical prefixes of 58 matrices. These checks cover what the code reads. The archive constrains what they can establish.

There were 312 fields with a captured card by five minutes before the start. In 283 the starting lineup matched the result version. Of their 2,802 runners, 118 had a change in recorded equipment. First prize matched in all 312. Most historical cards still reflect the final field, including scratches and potential corrections. The simulation asks who would win given that lineup. A true live validation must freeze the actual lineup, information timestamps and forecast before the race. Keep the original prediction even if the field later changes.

### Did the five-minute cutoff mean five minutes?

Among 7,642 TOTO races in the later test, 7,614 had both a scheduled and a recorded start within two hours of one another. The median recorded start was two minutes late, the 95th percentile 15 minutes late. There were 2,255 starts at least five minutes late (29.6%), including 414 at least 15 minutes late. Another 113 started early, six at least five minutes early. Published times may themselves be revised. When checking pre-race quotes, keep both the time to the advertised start and, after settlement, the time to the recorded start. Do not select quotes using a future timestamp.

The 283 matching pre-race fields had runner lists recorded a median of 129 minutes before schedule. In 282 the meeting, card and runners were all captured at least five minutes before **both** the scheduled and recorded starts. There were 27,659 links from those starters to their last 12 starts. For 25,306 links the time of first observation was unknown. For 391 the current result version was first seen after the cutoff, affecting 125 fields. An earlier version could have been available. Unknown observation times cannot be treated as timely.

| Retrospective filter | Races | Current | Deeper CatBoost | Six-way network | Combination |
| --- | ---: | ---: | ---: | ---: | ---: |
| Matching card by scheduled cutoff | 283 | 118 | 121 | 122 | 118 |
| Also meets recorded cutoff | 282 | 118 | 120 | 121 | 117 |
| Also excludes known late versions in last 12 starts | 157 | 63 | 60 | 66 | 61 |

The last set still had 13,403 links without observation times. On its 133 priced races the network picked 58 winners, the combination 54 and the favourite 57. The sample is small, selected and incomplete. The check covers the last 12 starts only. It cannot certify the as-of status of older histories, other starters, surface details or the archive as a whole.

## Replaying the full history

After the first 500 eligible races, forecasts cover **88,658 fields and 905,498 starters** from 24 May 2009 through 20 December 2026. All available earlier results enter training every second year. Horse and connection histories update after each complete date. At the initial origin there are too few forecasts to fit a mixture, so the two scores get equal weights. Thereafter the latest three available calendar years of earlier out-of-sample scores set the weights. The 2025 origin uses the already specified 2022–24 calibration. Its model, odds and combined probability scores match the separate later assessment exactly.

| Historical replay | All races | Complete odds | Accuracy with odds |
| --- | ---: | ---: | ---: |
| Eligible comparisons | 88,658 | 73,736 | |
| Current recipe | 30,452 | 24,726 | 33.53% |
| Selected combination | 34,936 | 28,416 | 38.54% |
| Closing favourite | — | 29,913.5 | 40.57% |

The combination's overall accuracy was 39.41%, compared with 34.35% for the current model. It led the refitted current model in every individual year. It beat the closing favourite in 2018 and 2024. The overall gap on priced races was −2.03 percentage points (paired-day interval −2.35 to −1.71). In 73,391 complete podiums with prices, the model's first pick placed in the top three 66.31% of the time compared with 67.79% for the favourite. Its top three included the winner in 71.37% versus 73.17% for the market.

### Six-way network versus the deeper CatBoost

For this check both families used the same 1,133 racing columns, the same dates of retraining and the same eligible fields. The network also saw ordered histories and learned several tasks, including the public support for each horse. This compares two complete ways of making a prediction. It is not a test of the architecture alone.

| Rolling forecasts | Races | Network | Deeper CatBoost | Net gain | Gain in percentage points, 95% interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2009–21 | 62,863 | 23,829 | 22,273 | +1,556 | +2.48 (+2.16 to +2.79) |
| 2022–24 | 16,243 | 6,852 | 6,650 | +202 | +1.24 (+0.72 to +1.78) |
| 2025–26 | 9,552 | 4,107 | 3,980 | +127 | +1.33 (+0.63 to +2.02) |
| All | 88,658 | 34,788 | 32,903 | +1,885 | +2.13 (+1.87 to +2.39) |
| Complete prices only | 73,736 | 28,273 | 26,702 | +1,571 | +2.13 (+1.86 to +2.40) |

The network won the comparison in **all 18 calendar years** including the partial years at either end. Overall accuracy was 39.24% against 37.11%. Both chose the same horse 63,434 times. The network alone was right 7,238 times and CatBoost alone 5,353 times. The original 6,897 vs 6,651 development comparison used one fit through 2021. The rolling replay used the 2021 and 2023 training origins during that period, which explains the different counts. The larger combination scored 148 more winners than the six-way network across the archive. This is a much smaller difference than the one between the network and CatBoost.

### How much of the network’s lead comes from agreeing with the favourite?

In the rolling replay, the models chose different horses in 25,224 races. The rows below cover those differences exactly once. The closing price is available here for evaluation only.

| Who picked the closing favourite? | Races | Network correct | CatBoost correct | Difference |
| --- | ---: | ---: | ---: | ---: |
| Network | 9,577 | 3,641 | 1,738 | +1,903 |
| CatBoost | 5,744 | 1,258 | 1,879 | −621 |
| Neither | 5,839 | 1,095 | 807 | +288 |
| Tied favourites | 64 | 16 | 15 | +1 |
| Incomplete odds | 4,000 | 1,228 | 914 | +314 |

Most of the difference (+1,282 of +1,885) came from races where exactly one of the two models picked a sole favourite. In the 5,839 races where the public preferred a third horse, that horse won 1,566 times. The network still beat CatBoost by 288 in those races. In the most recent 9,552 fields this last pattern was weak. On 349 such disagreements the network had 69, CatBoost 66 and the favourite 95. This breakdown describes observed choices. A horse's true ability can explain both popular support and accurate model predictions. We cannot assign the gain to market supervision from this comparison alone.

### How persistent is the signal from closing prices?

The first two years have no earlier model-vs-market forecasts to calibrate a correction. That leaves **71,191** races for the retrospective combination using the two estimates and subtracting shared information. Each period uses coefficients from past races only.

| Years | Comparable races | Model without closing odds | Favourite | Adjusted combination | Gain over favourite |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2011–21 | 50,286 | 37.94% | 39.92% | 40.75% | +0.83 pp |
| 2022–24 | 13,266 | 41.13% | 41.78% | 42.94% | +1.16 pp |
| 2025–26 | 7,639 | 41.54% | 43.00% | 43.78% | +0.78 pp |
| All | 71,191 | 38.92% | 40.60% | 41.49% | +0.89 pp |

The corrected estimate found 29,534 winners compared with 28,902 for the market and 29,258 for the simple fitted mixture. Its lead over the market was positive in each of 16 individual years. The 95% interval for the pooled lead was +0.70 to +1.07 points. Log loss was 1.6646 vs 1.7110. The dates and races overlap with the later test, and results for a given year can be close. This supports a prospective comparison of early prices. It cannot establish the same benefit before markets close.

### How much of that gain needs the larger model?

A secondary comparison kept the market, eligible books and past calibration windows fixed. It paired closing prices with the deeper CatBoost, then with the six-way network, then with the full model. The correction for shared knowledge is available for networks that learned the market distribution.

| Method with final prices | Winners in 71,191 | Accuracy | Winners in the last 7,639 |
| --- | ---: | ---: | ---: |
| Favourite alone | 28,902 | 40.60% | 3,284.5 |
| Deeper CatBoost and market | 29,116 | 40.90% | 3,295 |
| Six-way network and market | 29,230 | 41.06% | 3,297 |
| Six-way network, corrected | 29,428 | 41.34% | 3,326 |
| Full model and market | 29,258 | 41.10% | 3,297 |
| Full model, corrected | 29,534 | 41.49% | 3,344 |

The corrected six-way model led the favourite in 15 of 16 years (+526 winners, +0.74 points, interval +0.55 to +0.92). The full version led the corrected six-way model by 106 winners (+0.15 points, +0.03 to +0.28). The difference over the last two years alone was +18 (+0.24 points, −0.16 to +0.63). These checks were added after seeing the primary comparison. They support testing both with early snapshots.

Of 71,044 races with unique picks, the corrected full comparison moved away from the favourite in 8,701. It gained 2,621 winners and lost 1,994. The other 147 races with ties receive fractional credit in the overall figures. The gaps below are normalized implied probability differences between those two horses. These are descriptive slices after choosing the picks. No threshold was chosen from these results.

| Advantage of the market favourite | Changed picks | Favourite won | New pick won |
| --- | ---: | ---: | ---: |
| Under 2 pp | 2,393 | 538 | 672 |
| 2 to under 5 pp | 2,628 | 590 | 774 |
| 5 to under 10 pp | 2,369 | 551 | 732 |
| At least 10 pp | 1,311 | 315 | 443 |

## What improved accuracy

Our network is a local [FieldNet](../scripts/racing_lab/neural.py) trained from scratch with [PyTorch](https://github.com/pytorch/pytorch). There is no pretrained racing checkpoint or external inference service. The [CatBoost](https://github.com/catboost/catboost) baseline adds small decision trees. A split can test the class of a race, recent speed or starting lane. Successive trees correct earlier errors. The network learns combinations of numbers, reads the horse's previous starts in order with a GRU, then lets each horse compare itself with the other starters using attention. Its output is normalized within the field. The model can learn that the same kilometre time is impressive against one field but ordinary against another.

The six-way version learns six views of a runner with shared weights and different scaling of the inputs and hidden values. They are trained on the same races, with separate losses, then averaged. This borrows the idea of shared layers from [TabM](https://github.com/yandex-research/tabm) and the [ICLR paper](https://proceedings.iclr.cc/paper_files/paper/2025/hash/c1ba41c694834aeef91ae161711d4939-Abstract-Conference.html). These six views are distinct from training a whole network again with a different seed or combining several separately trained networks.

The search covered 392 named runs, 390 distinct configurations and 880 recorded checkpoints eligible for selection. The chosen recipe averages four 16-epoch networks with six, four, five and three views each. The fourth reads extra information about prior fields. Each uses 1,133 numeric columns in 37 groups and up to 12 starts of history. A 540-tree LightGBM model learns first place and a discounted signal from the order of the next finishers. The final winner score is about 0.851 times the average network score plus 0.167 times the tree score. Normalizing within each race gives win probabilities. Four further trees help estimate place, lead, gallop and disqualification. They can be skipped for winner-only scoring.

### Controlled development comparisons

All these runs score exactly the same 16,243 races. In the matched experiments, both families see the same underlying racing columns. The neural pipeline rescales the numbers using training data and supplies missingness indicators. CatBoost uses its tree splits. The four single-network variants with 1,133 inputs share the same initialization seed, width and training schedule.

| Predictor | Correct winners | Change against named reference |
| --- | ---: | --- |
| Current CatBoost with 44 inputs | 6,110 | Reference |
| Winner-only network with 44 inputs | 6,124 | +14 vs current |
| Same CatBoost settings with 1,133 inputs | 6,578 | +468 vs current |
| Deeper CatBoost with 1,133 inputs | 6,651 | +73 vs wider CatBoost |
| Winner-only network with 1,133 inputs | 6,557 | −21 vs matching CatBoost |
| Add the 12-start GRU only | 6,668 | +111 vs winner-only network |
| Add auxiliary tasks only | 6,793 | +236 vs winner-only network |
| Use both | 6,864 | +307 vs winner-only network |
| Six shared views, larger network and longer schedule | 6,897 | +33 vs both |

The auxiliary tasks teach conditional second and third place, the first named leader, gallop, disqualification, the crowd's distribution of support, and its favourite in settled training races. The gain from the tasks together cannot be attributed to a single one. In particular, previous odds as input and predicting what the public would think are different experiments.

The 6,897 and 6,651 models picked the same horse 12,943 times. Both got 5,885 right. Only the network got 1,012 right and only CatBoost got 766. Both missed 8,580. The net gain was 246 winners, or 1.51 percentage points (paired-day 95% interval +1.03 to +2.04). The network led by 87, 96 and 63 winners in the three years. Log loss was 1.59652 vs 1.64270. Repeating the six-way recipe with two more seeds produced 6,887 and 6,837 winners. In a separate controlled three-seed test, sharing three views instead of one improved the counts from 6,770 to 6,870, 6,761 to 6,814, and 6,730 to 6,850.

On the 10,687 races used to evaluate mixing rules in 2023–24, the original six-way network picked 4,532 winners. Combining that network with the deeper CatBoost found 4,525 and substituting LightGBM found 4,542. Four networks together found 4,532, adding the deeper CatBoost found 4,537 and adding LightGBM instead found 4,561. This is why a good standalone CatBoost result still deserves a separate test of its value in a mixture.

### Would the same recent starts help CatBoost?

I gave the deeper tree the network's previous 12 starts as 252 extra columns. Each start contributes 17 performance and race variables, elapsed time, two flags for unchanged driver and trainer, and one flag indicating a real start. The dates must precede the target day. Raw identifiers never enter the tree.

A separate training target combined the winner with public support. With a complete book, one third of the target was the actual win and two thirds the normalized distribution implied by all runners’ closing odds. Fields missing prices kept the ordinary win target. This changes the training label, whereas the network can learn public support as an auxiliary task with a separate output. Neither predictor is given the target race's odds at inference.

| Deeper CatBoost on 2022–24 | Inputs | Winners out of 16,243 | Log loss | Change in points, 95% interval |
| --- | ---: | ---: | ---: | ---: |
| Winner target, corrected baseline | 1,133 | 6,652 | 1.64422 | — |
| Add 12 individual starts | 1,385 | 6,650 | 1.64327 | −0.01 (−0.38 to +0.37) |
| Mix in public support | 1,133 | 6,579 | 1.65929 | −0.45 (−0.90 to 0.00) |
| Both changes | 1,385 | 6,572 | 1.65922 | −0.49 (−0.92 to −0.06) |

Each setting had one fit with seed 42 on the corrected matrix. Adding past starts had little effect on accuracy. Mixing the result with how people bet cost winners in both comparisons. The earlier uncorrected 6,651 remains the reference for the original comparison. This control does not identify a single component responsible for the network's lead or rule out other ways to train a tree.

### Which parts of the six-way network mattered?

After the primary comparison I ran 27 development fits. Each comparison kept the field, dates, number of training passes, output dimensions and three initializations fixed. I disabled a teaching task or replaced a whole group of inputs with zeros. The reference fits scored 6,897, 6,887 and 6,837. Positive winner differences favour keeping the item. Negative log-loss differences favour keeping it too.

| Item kept | Winners gained in the three runs | Mean gain | Change in percentage points, 95% interval | Log-loss difference |
| --- | ---: | ---: | ---: | ---: |
| All extra tasks together | +188, +271, +150 | +203.0 | +1.25 (+0.86 to +1.64) | −0.04023 |
| Public support and favourite | +160, +136, +56 | +117.3 | +0.72 (+0.36 to +1.08) | −0.02037 |
| Extra emphasis on the favourite alone | +1, −3, −54 | −18.7 | −0.11 (−0.31 to +0.09) | +0.00136 |
| Second and third place | +46, +45, −21 | +23.3 | +0.14 (0.00 to +0.29) | −0.00348 |
| Gallop and disqualification | +21, +42, +4 | +22.3 | +0.14 (+0.03 to +0.25) | −0.00041 |
| First leader | +40, +34, −9 | +21.7 | +0.13 (−0.01 to +0.28) | −0.00071 |
| Past forecast errors and derivatives | +62, +44, +12 | +39.3 | +0.24 (+0.04 to +0.44) | −0.00094 |
| People and pair histories | +18, +58, −4 | +24.0 | +0.15 (−0.03 to +0.33) | −0.00115 |
| Class and company blocks | +22, +27, −34 | +5.0 | +0.03 (−0.13 to +0.19) | +0.00037 |

The confidence intervals first average the three differences per race and then resample whole days. The unrounded lower bound for second and third place is slightly negative. These are exploratory tests with overlapping inputs and outcomes. Several small effects vary with initialization. The rows do not add up. The time windows, prior odds and race-day exclusions were unchanged.

- **Learning what bettors think helped**. Learning the full support distribution was much more useful than adding a second instruction to identify the favourite. With the latter instruction removed, the three runs scored 6,896, 6,890 and 6,891. A forecast for a new race still requires no current price.
- **Earlier mistakes were useful**. The error summaries use past out-of-sample forecasts, the market and the eventual outcomes, updated after a completed day. Disabling them also disabled two downstream summaries. It did not erase a horse's earlier results.
- Teaching gallop and disqualification alongside winner prediction helped in all three trials. Incidents in the current field are unknown at inference. Past incidents are available in both variants.
- Removing the main connection or class blocks does not remove every trace of driver changes, class or opposition. The result measures additional information in those particular blocks.

### Could a cheaper model learn from a stronger one?

I ran 15 further development fits using the three matched seeds. The reference network learned the distribution of public support without an extra task for the top favourite. To test knowledge transfer I replaced 35% of the win target with probabilities from four networks trained only on still earlier races. Those forecasts covered the last 62,863 of the 63,363 training fields through 2021. The first 500 retained the ordinary win target. None of the probabilities came from closing-price blends or predictions of races already in the teacher's training data. Each fit scored the same 16,243 races from 2022–24.

| Network | Mean winners without extra forecasts | With extra forecasts | Change in percentage points, 95% interval |
| --- | ---: | ---: | ---: |
| 1,133 columns, six views | 6,892.3 | 6,860.7 | −0.19 (−0.40 to +0.01) |
| 442 columns, six views | 6,745.3 | 6,744.3 | −0.01 (−0.15 to +0.14) |
| 442 columns, three narrower views | 6,731.7 | 6,734.3 | +0.02 (−0.14 to +0.16) |

The simplified data pipeline cost 147 winners on average when holding network size fixed (−0.91 points, −1.28 to −0.52). Reducing the width and number of views after that cost another 13.7 on average (−0.08 points, −0.28 to +0.10). The extra forecasts did not make up the gap. This is different from the benefit of adding earlier mistakes as inputs. Here we used the earlier predictions as partial answers during training. These experiments played no part in selecting or rerunning the primary comparison.

### Different fields and disciplines

The development controls included specialist recipes. In a 2024 test the warmblood specialist added 27 winners in 2,921 fields. An earlier specialist lost 17 on the same races. The second cold-blood specialist added two in 1,580, the pony specialist lost 16 in 763, the monté specialist added one in 231, and the sulky specialist added 31 in 5,033. Some fields count toward both their breed and their discipline. The evidence varies with the model used. The selected recipe uses common weights with separate historical records for breed and racing discipline.

### Racing inputs and negative results

- The largest consistent single addition to basic tree models was to compare a horse with this field. It added 199, 163 and 175 correct picks for CatBoost, LightGBM and XGBoost. The broader models include strength of opposition, beaten rivals, class moves, adjusted times, draw, handicap, rest, previous shoe and sulky choices, earlier breaks, qualifying runs and starts following absences. A location change is a travel proxy. We have no measured stable-to-track journey.
- Driver and trainer history, horse–driver, trainer–driver and horse–trainer relationships, and the horse's own form include both recent and longer windows. In a separate correction to a development network, a driver's lifetime record added ten winners in 2024. The last 12 alone cost two. Driver–trainer history added eight over the lifetime and six over ten starts. Month of year and hour of day alone failed to help that model. Effects from single additions cannot be added together.
- Historical mistakes enter subsequent predictions only after earlier forecasts have been scored. Learning corrections from mistakes improved some probability scores, with no consistent improvement in winner accuracy. A hard rule excluding horses at risk of breaking would also miss winners. Follow the [Hippos disqualification rules](https://www.hippos.fi/raviurheilu/ravikilpailusaannot/juoksun-hylkaamisen-syyt/) when interpreting the overlapping outcome codes.
- We tried different ranking and binary objectives, conditional finish positions, expected rank, margins, extra emphasis on the nearest challenger, individual horse and relationship history, specialist models, simulated pace, recency weighting, numerical basis functions and several mixing rules. Penalizing the closest challenger cost 23 or 128 winners depending on weight. Adding second and third as partial winners cost 56. Adding time gaps to the training target cost 26 in a matched test. These results concern this archive and these settings.
- Background for the experiments includes [position-based modelling of Swedish races](https://www.tandfonline.com/doi/abs/10.1080/08839514.2018.1536105), [CatBoost ranking objectives](https://catboost.ai/docs/en/concepts/loss-functions-ranking), [numerical feature embeddings](https://papers.nips.cc/paper_files/paper/2022/hash/9e9f0ffc3d836836ca96cbf8fe14b105-Abstract-Conference.html), [Suhonen on Finnish betting markets](https://ideas.repec.org/a/fep/journl/v24y2011i1p55-63.html) and [Benter on combining racing predictions and public probabilities](https://gwern.net/doc/statistics/decision/1994-benter.pdf).

## Evidence from other data

### What happened during races

There are 85,661 fields with timing text. We parsed 85,607 groups of numerical marks. A horse could be identified at the first split in 84,599 standard sequences, and that horse won 30,301 times (35.8%). In the 83,832 with unambiguous podiums, the early horse made the top three 53,908 times (64.3%). There were at least two distinct identifiable horses in the intermediate references for 23,444 races. These references cannot reconstruct every horse's position, travelled distance, lane changes or final sprint.

All 89,158 eligible races had a first prize. An earnings ceiling could be read from 38,024 race descriptions. Front shoeing was recorded in 840,036 of 910,934 starts and American sulky status in 386,788. These counts include explicit negative answers. They describe the stored version, which can differ from the pre-race declaration. A clock validation specific to slow pony performances recovered 19,464 recorded times above 180 seconds per kilometre.

All 89,158 races contained a nonempty TotoTV link field. The minimized data retained only a yes/no flag. The count tells us how often the field was filled in, without establishing how many recordings remain available or can be licensed for analysis.

We can already use past leads, pace, speed relative to competition, previous leader changes, recoveries from breaks and competition for the lead. A separate comparison of 162 later timestamped fields found no gain in winner count from current equipment. Only 91 fields had a verified earlier result from the same meeting observed by the cutoff. Recording timestamped surface, scratch, driver and equipment updates is more defensible than assuming that a final database row was visible beforehand. There is published research on [shoeing and risks in Swedish harness racing](https://research.slu.se/en/publications/benefits-and-risks-of-barefoot-harness-racing-in-standardbred-tro/).

[Yellow Tracker](https://www.yellowtracker.fi/) and a [Finnish broadcast announcement](https://www.sttinfo.fi/tiedote/62375523/tototvn-ja-mtvn-ravilahetyksiin-tulee-hevosten-paikannusgrafiikka?publisherId=54808465) point to the possibility of positioning data. [ATG X-Labs](https://kmtid.atgx.se/) illustrates another source of sectional information abroad. The first request to a data provider should be for permitted, timestamped per-runner times, speed, lane and distance. A video link by itself gives no evidence that a download, historical feed or reuse is allowed. No videos were downloaded. With licensed footage, compare a sample against known times and identities, account for cuts, occlusion and changing camera scale, and keep low-confidence identities missing. [Tracking research](https://pmc.ncbi.nlm.nih.gov/articles/PMC3391435/) gives context.

### Did the splits help predict winners?

In a matched GPU CatBoost comparison, adding 25 pace and early-lead columns to the 44 basic inputs took the count from 6,114 to 6,181 on 16,243 development races. That is +67 (+0.41 percentage points). These were GPU fits on both sides. The separate reference fitted on CPU found 6,110. The same group of columns added 12 winners to basic LightGBM and cost 14 with XGBoost. All three improved log loss. The group includes pace from earlier splits, earlier wins from the front or behind, driver and lane history and estimates of pressure from rivals. Its gain cannot be assigned solely to timing.

For the six-way network, teaching it to identify the first leader while it learned the winner added 21.7 winners on average over three developmental fits. That comparison leaves earlier split data intact on both sides. It measures the extra teaching task, with an interval that includes zero. The selected combination predicted the first named horse in 48.18% of 9,257 later fields with a usable reference. Final times and splits of the event being predicted are never available to it.

I would keep using earlier split data and Hippos going reports. External weather archives can remain research material. They are unnecessary for scoring with the selected models.

### Pedigree

Of 36,504 active horses, 3,281 had a birth year and both parent links (114,335 starts). Of 3,529 distinct linked parents, 1,234 raced in the sample. Absence of races remains unknown. Parents' own form is distinct from other offspring's performances. The target horse and same-day evidence are excluded from family history. Tests included sire, dam, age, sex, progression, siblings, risk and transfer to new distances and start methods. On the 371 recent fully profiled fields, the broad family adjustment lost 11 winners. An exploratory novice subset looked more promising but gives no firm basis for promotion. Profile availability can reflect later collection choices. The chosen network excludes profile availability and these pedigree features. See [Finnish trotter genetics](https://pubmed.ncbi.nlm.nih.gov/22785161/) and the [Hippos Heila registry](https://www.hippos.fi/hevoskasvatus/suomen-hippos-julkisti-uudistetun-jalostusjarjestelmansa-heilan/).

### Forecast versus observed weather

I matched observations to the hour ending at or just after the scheduled start, choosing nearby stations for each quantity separately within 35 km. There were 71,233 temperature matches, 65,551 precipitation observations and 66,257 wind matches. All three were present for 60,687 races. Archived forecasts covered 13,587 races. Missing precipitation is distinct from zero.

- Of 8,182 recent matched hours, the previous day's forecast indicated at least 0.2 mm in 816. Nearby gauges confirmed 390, leaving 426 false alarms. They also recorded 284 wet hours that the forecast missed. Median gauge distance was 8.7 km. A forecast archive cannot establish exactly what a bettor or the service knew.
- Comparing the same horses in the same discipline under both conditions, officially heavy going was associated with 1.90 slower seconds/km relative to prior comparable form (4,039 horse–discipline pairs). A wet hour was associated with 0.67 slower seconds/km (4,901 pairs). These are associations. Weather, surface, temperature, season and opposition can move together.
- Under a common history mask, the earlier observed conditions yielded 3,661 winners vs 3,637 using earlier forecast conditions over 8,745 races. The gain was +0.27 percentage points (95% interval −0.01 to +0.56), with log loss 0.00010 worse. The baseline found 3,638. Expanding the station history did not deliver a consistent improvement. The selected model uses guesses about the speed of a track from **earlier** results. It does not take realized current weather as input.

Sources include [Open-Meteo Previous Runs](https://open-meteo.com/en/docs/previous-runs-api) and its [terms](https://open-meteo.com/en/terms). Processed hourly observations are from Ilmatieteen laitoksen avoin data, säähavaintojen tuntiarvot, under the [FMI licence](https://www.ilmatieteenlaitos.fi/avoin-data-lisenssi) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). See [measurement definitions](https://www.ilmatieteenlaitos.fi/neuvoja-havaintosuureisiin) and [FMI WFS examples](https://en.ilmatieteenlaitos.fi/open-data-manual-wfs-examples-and-guidelines). I aligned times, selected stations, processed missing codes and aggregated historical comparisons. Two July station groups in 2009 and 2010 required geographical queries restricted back to the original station IDs. Keep the 510 cached public files for reproducibility. No racing record was sent to a weather provider.

## Local training and forecasts

I refitted all four networks and five trees using the 89,158 eligible races through 20 December, with calibration still fixed from 2022–24. The offline snapshot was taken at 20:33:15 UTC on 20 December. Of 33 later cards, 30 open fields on 21–23 December with 318 active starters cleared the preview checks. Those estimates are preserved in `data/racing-lab/ready/forecasts.json` with program numbers, capture time and training horizon. They are dated simulations of what was knowable from this capture. They should never replace a fresh check for withdrawals.

### A genuine forward check

At **14:58:34 Helsinki time on 21 December** I recomputed and froze predictions for the combination, six-way network, deeper CatBoost and current CatBoost recipe on this PC. All were trained through 20 December. The 30 races were scheduled 2.36–54.19 hours later, across Jokimaa, Killeri and Teivo. The original source still recorded all 30 as unsettled. These are forecasts based on an earlier card. There was no live recheck of late changes. All four models used the same field.

The six-way network agreed with the combination on all 30 top picks, the deeper CatBoost on 24 and the current recipe on 17. Agreement is not accuracy. There are no confirmed outcomes in this capture. Open `data/racing-lab/cards.html` to see the selections and expand each race for the probabilities. The sheet has no names, source identifiers, live odds, external assets or requests.

The local freeze record is `data/racing-lab/issued.json`. Its SHA-256 digest at issue was `e92e64bc304f08de46a14025ba73e79f9d7d0b1e7710c1d2c727a8b125d4ec36`. The [scorer](../scripts/racing_lab/prospective.py) checks this digest, the scheduled cutoff and lineup signature. It realigns by program number, reports changed, absent, late or unsettled fields separately, and scores the odds on complete books only. It also checks the actual start if a plausible time is present. If a later capture becomes available under separate authorization, use the saved predictions as issued. A new model or a new scratch must never silently rewrite them.

### CPU prediction from prepared fields

Local Linux measurements on the same 30 open cards and the same weights, with one compute thread, 1.5 CPUs and 2,304 MiB available to the process. Timings are median / 95th percentile in milliseconds, 100 repeats per row, model already loaded.

| Work | One race | Batch of 30 |
| --- | ---: | ---: |
| Six-way network | 2.44 / 3.92 | 41.95 / 51.07 |
| Full combination, original code | 10.91 / 14.55 | 212.07 / 232.39 |
| Full combination, shared work | 8.92 / 12.34 | 148.36 / 162.87 |
| Same model, win probabilities only | 7.42 / 10.15 | 128.09 / 141.79 |

The complete package uses 21.17 MB of model files. Loading, unpacking the input and scoring all 30 fields once took 0.50 seconds after Python imports, with 383 MiB peak process memory. Sharing normalized inputs only within a single call, reusing tree matrices and skipping empty runner slots in the wide layer reduced the median batch cost by 30%. Across all 318 starters the largest CPU/GPU probability difference was under 0.00000024. Initial GPU export used lower precision in recurrent operations. For export only, full float precision removed that discrepancy within the original tolerance. All 30 winner picks were unchanged. Weights and previously frozen historical scores are untouched.

In a separate side-by-side run on the Windows CPU using one compute thread and identical cards, median winner-only latency for current CatBoost, deeper CatBoost, the six-way network and the full combination was 1.16, 2.31, 2.30 and 8.40 ms for one race. For 30 together it was 1.28, 4.97, 40.92 and 139.42 ms. The two middle models were effectively tied on individual calls and quite different in bulk. Preparing all the history is a separate cost.

### What fits under the server’s limits

All experiments were local on the owner's PC. A local Linux container used 1.5 CPUs and 2,304 MiB to model the current predictor limits, with one numerical worker and no network. This tests the memory limit and CPU path. It cannot measure actual VM throughput or live database latency. The PC uses a GeForce RTX 4090 for the CUDA experiments and CPU for the matched CatBoost fits. Contention changed throughout the day. Do not compare single training times as hardware-independent speedups.

| Single network trained through 20 Dec on prepared inputs | Representation | Fit time | Peak process RSS |
| --- | --- | ---: | ---: |
| 1,133 inputs with last 12 starts | 8-bit packed inputs | 22m 20s | 2.05 GiB |
| 364 selected inputs with last 12 starts | 8-bit packed inputs | 8m 48s | 1.53 GiB |
| 442 inputs with last 12 starts | 8-bit packed inputs | 8m 46s | 1.37 GiB |

The 364-column model chooses columns using only earlier training examples. Building those columns still needs the larger feature pipeline. The 442-column version intentionally limits the builders. Its raw-capture rebuild took about 8m 40s across isolated stages, or about 17m 26s including training. Replaying all prior history into memory from the local capture took 93.5 seconds. After that, preparing a fresh field and scoring it took 4.81 ms median and 8.06 ms at the 95th percentile over 30 repeats of 30 fields. These timings exclude the real database and HTTP requests. All 30 winner choices matched the original replay. An earlier difference in the order of summing floats across Python versions was corrected. An 8-bit code for missing values is distinct from a measured zero.

These smaller training runs are separate from the selected full-precision ensemble. Even the compact rebuild peaked near the memory ceiling in one stage. A dense CPU fit of the winner tree required roughly 5.59 GiB of process memory and 18m 30s with an 8 GiB allowance. An alternative column-by-column build finished under the smaller limit but exhausted the available memory budget, warned about resetting categorical settings and changed two of 30 picks. A repeat with the ordinary histogram pool confirmed the mismatch. The ordinary dense Linux and Windows trees agreed. I would keep the dense training recipe elsewhere unless there is a separate, sufficiently large training worker.

### How much memory does the full history need?

I repeated the full pipeline on this PC in a network-isolated Linux container. Rebuilding the 37 input groups for the selected models from the approved snapshot and previously archived forecasts took 16m 50s including scoring. This is the sum of 15 separately timed processes, substituting the corrected connections run. The working matrices took 4.62 GB. The forecast process itself took 4.86s from startup. No active SQLite archive or web requests were involved. The previous forecasts supply historical errors. Computing them again from scratch would require separate historical training runs.

The first rebuild exposed a difference in rolling values near zero. After correction, I compared the independently computed Linux predictions to the stored GPU forecasts across all 30 cards. All 318 runners ranked in the same order. The largest absolute difference in win probability was below 0.00000037 and the maximum over all five targets below 0.00000076. A separate comparison with the frozen, timestamped CPU record found a maximum win difference below 0.00000040.

I then changed the two largest output stages to write successive blocks of rows to disk. Across all 911,252 rows including open cards, every value and column name in these two stages agreed with the respective previous calculation. Empty or incomplete files cannot be mistaken for finished blocks because the column manifest is written last and the row count is checked.

| Preparation stage | Columns | Peak memory before → after | Seconds before → after |
| --- | ---: | ---: | ---: |
| Form, conditions, pace and field comparisons | 278 | 2,158 → 1,187 MiB | 267.1 → 364.2 |
| People, partnerships, risk and profile history | 167 | 1,666 → 1,083 MiB | 178.2 → 166.7 |

These are single cold process measurements on a busy machine. “Peak” measures memory charged to the container including its file cache. The first stage was appreciably slower. The next largest unchanged stage was 1,620 MiB. Substituting these times gives about 18m 15s for the whole run, a projection using measurements from different runs. Neither number is the cost of updating one race.

### Training the six-way network without a GPU

A direct CPU training trial with 256 races per batch ran out of memory under the 2,304 MiB cap. In the revised implementation, a batch is processed 32 races at a time. Each set of 256 still gets a single optimizer update. Win and placing losses weight races equally. Incident losses weight starters equally, including uneven final batches. The training matrix uses 8-bit codes with a separate code for missing values. Weights and computations use floating point. A small gradient check with dropout disabled validates the two loss scales against an unsplit batch.

The first successful CPU fit trained on 63,363 races and scored the original 16,243 development races. It took **101m 10s**, with 2,294 MiB peak process memory. The container touched the cap without an out-of-memory event. It picked **6,886 winners**, 235 more than deeper CatBoost (+1.45 points, +0.96 to +1.95), and 11 fewer than the GPU version (−0.07 points, −0.33 to +0.18). The two networks chose different horses in 918 fields, with 237 hits unique to CPU versus 248 unique to GPU. Low average differences do not guarantee identical forecasts. Changes include hardware, arithmetic, input precision and dropout draws.

For the next trials, training skipped empty positions in the history and first dense layers, restoring the field layout before attention. In a separate computation test with synthetic features and real sizes for 2,048 races, median time per 32-race batch fell from 219 to 157 ms over 64 batches. This comparison measures part of a training step. It does not estimate end-to-end retraining speed.

### Complete CPU fit and independent scoring

The optimized six-way network completed all 16 passes on **89,158 races, 910,934 starters** from the corrected matrix. I used the same local Linux limits, packed 1,133-column inputs and 12-start histories. The 30 open cards and their 318 starters entered only the prediction step. The training code measured 6,012.3 seconds (100m 12s) and the surrounding Linux process measured 6,015.9 seconds. Both are container timings. The host clock spanned roughly 107 minutes under concurrent load. Preparing the racing history is separate.

Peak memory charged to the container was 1,930 MiB, leaving 374 MiB below the limit, with zero memory-limit or out-of-memory events. Linux reported 2,008 MiB of peak process RSS. These metrics account for shared file pages differently. The result supports an isolated CPU training worker. It does not show that the live VM can safely retrain alongside its other jobs or meet the same wall time.

The saved network weighs 2.60 MB. I exported a standalone winner package in `data/racing-lab/solo-cpu`, with weights in `cpuSixFull`. Its counterpart from the GPU fit is `solo-gpu`, with weights in `preciseNets`. Both packages use the same schema and explicitly separate the reference outputs from the model inputs. The official forward record remains the original `issued.json`.

- Reloading the CPU fit on Windows and on the independently rebuilt Linux features preserved the full order in all 30 fields. Absolute differences from the original output of that fit were below 0.00000006. Under the same checks, the GPU-trained network's CPU implementation agreed within 0.00000064. No test score files were needed for the independent forecast.
- Comparing the **two different fits**, all 30 first picks agreed, while 56 of 318 runners changed rank. The mean absolute probability difference was 0.64 percentage points and the maximum 5.98 points. Those fields have no outcomes in this snapshot. Agreement is a portability check only.
- On Linux with prepared inputs, the CPU-trained network took 138 ms to load and score all fields after Python imports. With the model loaded, 100 repeats gave **2.09 ms median, 4.78 ms p95** per race and 35.71 / 62.09 ms for all 30. Peak scoring process RSS was 340 MiB. This makes inference a much smaller issue than reconstructing and continuously maintaining the racing history.

### How accurate is the CPU recipe?

I tested the exact optimized CPU training recipe separately, fitting only on the **79,606 races through 2024**. The first 15 training passes were not scored. The final saved scores covered every one of the later 9,552 races. This is a feasibility check on an already examined period. It was never used to adjust the original selection or replace the frozen forecasts.

| Training method | Winners in 9,552 | Accuracy | Winners in 7,639 priced races | Log loss, all races |
| --- | ---: | ---: | ---: | ---: |
| Six-way network, CPU and packed inputs | 4,110 | 43.03% | 3,154 | 1.56121 |
| Same architecture, original GPU fit | 4,107 | 43.00% | 3,153 | 1.56330 |
| Original deeper CatBoost | 3,980 | 41.67% | 3,077 | 1.60990 |
| Refitted current CatBoost recipe | 3,622 | 37.92% | 2,773 | 1.71114 |

The CPU network gained 130 winners over deeper CatBoost (+1.36 points, +0.67 to +2.03) and 488 over the current recipe (+5.11 points, +4.27 to +5.95). Its three-win difference from GPU was +0.03 points (−0.33 to +0.42). The two fits disagreed on 607 races, with 185 won by the CPU choice and 182 by the GPU choice. Identical counts of 4,110 for this CPU model and for averaging the three GPU seeds above are coincidental.

The network's CPU fit won 41.29% of fields with complete prices compared with the closing favourite's 43.00%. Hardware choice did not solve the market gap. This fit took 85m 25s inside Linux. The container peaked at 1,715 MiB, the process at 1,984 MiB RSS, with no memory-limit events. CPU training can be scheduled independently of inference. These results establish local feasibility under a matching resource ceiling. They do not measure throughput or spare capacity on the actual VM.

### Should we retrain every time results arrive?

In the 2023–24 development replay, a single network was retrained from scratch at five different frequencies. With 10,687 fields, the counts were 4,514 for a single initial fit, 4,521 annually, 4,509 twice a year, 4,486 quarterly and 4,512 at 500-race intervals. The last policy trained 22 times including the first fit. All policies had access to the same history through the previous race day. The intervals for the changes in accuracy all included zero.

I then ran a second replay with the selected four networks and winner tree, holding the mixing weights fixed. The original model had learned from every eligible race through 2024. The annual refresh added results through 2025. The twice-yearly policy also retrained in July of both years. For each new origin only earlier outcomes were available.

| 2025–26 policy | Fits including first | Winners in 9,552 | Winners in 7,639 priced races | Log loss, all races | Change in accuracy vs fixed, 95% interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixed | 1 | 4,123 | 3,173 | 1.55752 | — |
| Annual | 2 | 4,116 | 3,172 | 1.55575 | −0.07 pp (−0.30 to +0.17) |
| Twice a year | 4 | 4,133 | 3,186 | 1.55593 | +0.10 pp (−0.18 to +0.39) |

Twice-yearly refreshes changed the top pick in 323 races. The new choice won 96, the original one 86. Both refresh policies improved log loss a little. These results give little evidence for a particular schedule on winner accuracy. A periodic challenger trained on accumulated results can be evaluated before adoption. Keep the form data current even between fits.

### Operating recommendation

The existing production service still uses CatBoost. It can already watch for eligible results, fit challengers and require validation before promotion. Its 500-race trigger is distinct from updating a horse's recent form, which can happen after every completed race day regardless of when weights change. No new dependency, infrastructure change, scheduled task, collector or deployment is part of this local research.

A sensible next step is to retain the current service while recording timestamped forecasts from a frozen challenger in parallel. Keep the candidate's inputs, complete field signature, model version, target start and prediction times. Distinguish later changes and scratches. Score identical fields after confirmation, compare paired winner accuracy and log loss, monitor probability calibration, and require a subsequent unseen period before replacing the incumbent. Keep model parameters separate from the history state. Only promote an immutable checked package if its input schema, digests and parity tests match. If it fails to load or if inputs are stale, retain the previous known model. An automatic monthly PC task is unnecessary for inference.

The highest-value new source to validate is the **timestamped pre-race** market. Use only a permitted observation actually recorded by the forecast cutoff, preserving quote age, the field it covers and missingness. Evaluate the 60, 30, 15 and 5 minute horizons separately. Compare the sport model, a same-time favourite, and a blend fitted only on earlier snapshots. Keep the official final odds as a second retrospective reference and give a coverage count for every horizon. The private Toto pilot was outside this extract. The early movement of the market cannot be reconstructed from its closing prices.

## Reproducing the study locally

The research lives in [scripts/racing_lab](../scripts/racing_lab). Inputs, plans, model files, predictions and the offline HTML report stay under ignored `data/racing-lab`. Keep that directory private. Leave the live collector alone. The following commands read the existing local matrices or cached scores. All output directories and files mentioned as new must be unused because the writers protect existing results.

Use the project's Python 3.11 environment with CatBoost 1.2.10. Helsinki timestamps need the IANA time zone database. On this Windows machine it comes from the existing `tzdata` package, so use the virtual environment with site packages enabled. This installation also has private local wheels for PyTorch 2.10.0+cu126, LightGBM 4.6.0 and XGBoost 3.1.3. The separate Linux tests used Python 3.12 and PyTorch 2.10.0+cpu. The live images and requirements files are unchanged.

```powershell
$r = 'data/racing-lab'
$py = '.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path "$r/packages").Path + ";" + (Resolve-Path "$r/neural").Path
$env:OPENBLAS_NUM_THREADS = '2'
$env:OMP_NUM_THREADS = '4'
$env:MKL_NUM_THREADS = '2'
& $py -m unittest discover -s tests -p test_racing_lab.py
& $py -m scripts.racing_lab.report $r "$r/report-copy.html"
```

[recipe.py](../scripts/racing_lab/recipe.py) contains the actual selected input groups and settings, independent of the experiment sweep. To rebuild the candidate **from the prepared local matrices**, generate fresh calibration predictions first, then fit through 20 December on the second matrix containing unlabelled cards. Run in sequence. Do not start a second GPU trainer. A fresh capture needs fresh matrices, forecasts and a new cutoff. The following names are for an optional separate reproduction.

```powershell
& $py -m scripts.racing_lab.recipe "$r/recheck"
& $py -m scripts.racing_lab.models "$r/study" "$r/recheck/trees.json" "$r/recheck/trees"
& $py -m scripts.racing_lab.neural "$r/study" "$r/recheck/nets.json" "$r/recheck/nets"
& $py -m scripts.racing_lab.recipe "$r/recheck" --calibrate "$r/study"
& $py -m scripts.racing_lab.recipe "$r/refit" --dates 2026-12-21 2027
& $py -m scripts.racing_lab.models "$r/forward" "$r/refit/trees.json" "$r/refit/trees"
& $py -m scripts.racing_lab.neural "$r/forward" "$r/refit/nets.json" "$r/refit/nets"
& $py -m scripts.racing_lab.preview "$r/forward" "$r/recheck/calibration.json" "$r/refit/groups.json" "$r/refit/preview"
& $py -m scripts.racing_lab.serving $r "$r/refit/preview"
```

For the standalone six-way winner predictor, use the CPU option below. This writes a one-network plan that uses packed inputs, one numerical thread, 32-race passes and a 256-race update. It needs no LightGBM fitting, price at inference, or extra model for calibration. It estimates win probabilities only. The `stable-pc` matrix is the corrected equivalent of the original `forward` capture. These are offline research commands. They neither connect to production nor update the official predictions.

```powershell
& $py -m scripts.racing_lab.recipe "$r/solo-refit" --six-cpu --dates 2026-12-21 2027
& $py -m scripts.racing_lab.neural "$r/stable-pc" "$r/solo-refit/nets.json" "$r/solo-refit/nets"
& $py -m scripts.racing_lab.preview "$r/stable-pc" "$r/solo-refit/groups.json" "$r/solo-refit/preview"
& $py -m scripts.racing_lab.serving $r "$r/solo-refit/preview" --forecast "$r/stable-pc" "$r/solo-refit/check.json"
```

A new GPU fit can differ numerically, even with a fixed seed. The exact recorded forecasts remain in the original experiment directory. To audit those predictions with the stored plans, without refitting anything, use separate output names.

```powershell
& $py -m scripts.racing_lab.development "$r/study" "$r/review"
& $py -m scripts.racing_lab.evaluate "$r/study" "$r/locked.json" "$r/check-evaluation.json" --weather $r
& $py -m scripts.racing_lab.archive "$r/study" "$r/check-history.json" --end 2027 --locked "$r/walkExtended.json"
& $py -m scripts.racing_lab.cadence "$r/study" "$r/check-cadence.json"
& $py -m scripts.racing_lab.cadence "$r/study" "$r/check-refresh.json" --refresh "$r/refresh.json"
& $py -m scripts.racing_lab.timing "$r/study" "$r/private-20261220.jsonl.gz" "$r/locked.json" "$r/check-times.json"
& $py -m scripts.racing_lab.removals "$r/study" "$r/check-controls.json"
& $py -m scripts.racing_lab.guidance "$r/study" "$r/check-guidance.json"
& $py -m scripts.racing_lab.stability "$r/study" "$r/locked.json" "$r/check-stability.json"
& $py -m scripts.racing_lab.stability "$r/study" "$r/locked.json" "$r/check-cpu.json" --cpu
& $py -m scripts.racing_lab.stability "$r/study" "$r/locked.json" "$r/check-starts.json" --tree-memory
& $py -m scripts.racing_lab.serving $r "$r/ready"
```

### Rebuild the inputs from the local capture

For a cold reconstruction of the selected model's inputs, use the same frozen capture and the archived rolling forecasts in `walk`. The latter supply errors of older predictors on earlier dates. The feedback columns would need continued time-ordered forecasts on future data. These commands do not fetch weather, odds, results or any other data. Each stage runs in a separate process to release its working memory.

```powershell
$raw = "$r/private-20261220.jsonl.gz"
$matrix = "$r/rebuilt"
& $py -m scripts.racing_lab.dataset $raw $matrix --before 2026-12-21 --include-preview
& $py -m scripts.racing_lab.history $raw $matrix
& $py -m scripts.racing_lab.strength $raw $matrix
& $py -m scripts.racing_lab.sport $raw $matrix --bounded
& $py -m scripts.racing_lab.entities $raw $matrix
& $py -m scripts.racing_lab.ratings $matrix
& $py -m scripts.racing_lab.connections $raw $matrix
& $py -m scripts.racing_lab.memory $matrix
& $py -m scripts.racing_lab.opposition $matrix
& $py -m scripts.racing_lab.circuits $raw $matrix
& $py -m scripts.racing_lab.clocking $raw $matrix
& $py -m scripts.racing_lab.feedback $raw $matrix "$r/walk"
& $py -m scripts.racing_lab.track_speed $matrix "$matrix/conditions.json" --meeting-only $raw
& $py -m scripts.racing_lab.matchups $matrix
& $py -m scripts.racing_lab.serving $r "$r/ready" --forecast $matrix "$matrix/check.json"
$hash = 'e92e64bc304f08de46a14025ba73e79f9d7d0b1e7710c1d2c727a8b125d4ec36'
& $py -m scripts.racing_lab.sheet "$r/issued.json" $hash "$r/sheet-copy.html" --fields "$r/forward"
```

Only after receiving a later, separately authorized local capture of the same format, score the original record with `& $py -m scripts.racing_lab.prospective score "$r/issued.json" $hash "$r/later.gz" "$r/outcomes.json"`. There was no later capture for this study.

For the development-only tree comparison, `& $py -m scripts.racing_lab.history $matrix --prior-starts` expands each horse's preceding 12 starts to 252 numeric columns. Use the already prepared main history. The individual experiment plans remain local in `treeMemory.json`, `stability-cpu.json`, `stability-lgb.json`, `stability-gpu.json`, `cpuSixBounded.json`, `cpuSixLate.json` and `cpuSixFull.json`. The latter two include additional checkpoints for timing. The CPU development trial predates the optimization that skips padded starters during training.

### Verification on this PC

- The research environment ran `python -m unittest discover -s tests -p test_racing_lab.py` (78 passed) and `python -m unittest discover -s tests -v` (325 passed). The optional low-memory LightGBM experiment emitted warnings about raw data and categorical settings. That training path was excluded from the recommendation. The ordinary project virtual environment ran the same focused file with 56 passes and 22 skips for optional libraries.
- A separate minimal Windows check with `python -S` hid the installed time zone database. Two Helsinki-time tests failed in that artificial environment. The ordinary Windows environment passed them, as did the isolated Linux standard-library run (6 passed, 72 optional tests skipped). No test relies on an implicit UTC fallback.
- `node --test tests/ui.test.mjs tests/photos.test.mjs tests/track-map.test.mjs` passed 48 tests. The eight JavaScript modules passed `node --check`. The offline report was opened in Chromium at 320, 390, 860, 1,024 and 1,280 pixels. The filters, disclosures, timeline, jump links, keyboard controls, offline behavior and overflow checks passed. The private card sheet was checked at 320, 390, 860 and 1,280 pixels.
- Ruff checked 56 Python files in the local study and tests. Formatting retained the same parsed Python programs and line endings. `docker --context desktop-linux compose --profile '*' config --quiet` succeeded. The existing project services were never started or modified for these checks.
- The independent Linux replay used a separate local image with networking disabled. Both versions of the standalone network reproduced all rankings under Windows and Linux. The original locked comparison, the numerical sensitivity analysis, and forecasts for future races are kept separate.

### Where to look

- The source preparation and eligibility checks are in `snapshot`, `inventory`, `dataset`, `blocks`, `podium` and `asof`. Keep the minimized snapshot and cached inputs private. The source watermark and lineup signatures must match. No connection to the production database is needed for the commands above.
- `connections`, `sport`, `strength`, `history`, `entities`, `pedigree`, `clocking`, `memory`, `circuits`, `opposition`, `matchups`, `ratings`, `experience` and `feedback` maintain historical features. `stations`, `observations`, `conditions`, `track_speed`, `weather`, `weather_analysis` and `sensitivity` cover weather. The forecast and observed histories have distinct exposure masks.
- `models`, `neural`, `scenarios`, `salience`, `signals`, `corrections`, `probes`, `tuning`, `development` and `selection` support experiments. `development.csv` lists the individual development scores. `locked.json` identifies the later test, and `walkExtended.json` identifies the corresponding historical fits.
- `removals` and `guidance` record development controls on the six-way network. `ensemble`, `scoring`, `trios`, `comparisons`, `evaluate`, `archive`, `stability` and `cadence` assess winners, probabilities, podiums, repeated fits and refresh policies. `recipe`, `preview`, `serving` and `replay_cost` cover repeat fitting and local runtime checks. `timing`, `prospective` and `sheet` audit timestamps and preserve the private cards. `report.py` combines the aggregated results with the offline HTML, CSS and JavaScript. No network request is needed to open it.

Related projects include this [Finnish racing bot](https://github.com/kjkalliojarvi/veikkaus_bot), a [Swedish trav project](https://github.com/rodtjarn/trav/blob/main/MODEL_TRAINING_GUIDE.md) and [RaviNero](https://ravinero.fi/?route=about). Their populations, timestamps and evaluation rules are different. No external accuracy claim was used as a benchmark.
