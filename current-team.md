# Current FPL team

Last updated: 26 December 2026

Snapshot read from the signed-in FPL Transfers page for Gameweek 17 (deadline Sat 26 Dec, 11:00). Prices of the other 12 players are FPL's exact selling prices, read with the pitch overlay set to Selling Price. Fixtures are as shown on the page.

Gameweek 17 transfers, as reported by the manager and not re-read from the FPL site: Rogers, Mbeumo and Evanilson out; B.Fernandes, Gomez and Calvert-Lewin in. Their prices, the bank and the free transfers left are worked out from the local data.

Gameweek: 17  
Bank: £0.7m  
Free transfers: 2  
Chips: Wildcard played GW4; Triple Captain played GW3; Free Hit and Bench Boost available

| Player | Club | Price | Opponent | Venue | Selection |
| --- | --- | --- | --- | --- | --- |
| Raya | Arsenal | £6.1m | Crystal Palace | Away | GK |
| Scherpen | Ipswich Town | £4.3m | Brentford | Home | GK |
| Gabriel | Arsenal | £8.1m | Crystal Palace | Away | DEF |
| Konsa | Arsenal | £4.5m | Crystal Palace | Away | DEF |
| Ajer | Brentford | £4.6m | Ipswich Town | Away | DEF |
| Van Hecke | Spurs | £5.1m | Bournemouth | Home | DEF |
| De Cuyper | Brighton | £5.2m | Fulham | Away | DEF |
| B.Fernandes | Man Utd | £11.7m | Nott'm Forest | Home | MID |
| Tavernier | Bournemouth | £6.5m | Spurs | Away | MID |
| Lewis-Potter | Brentford | £5.6m | Ipswich Town | Away | MID |
| Groß | Brighton | £6.2m | Fulham | Away | MID |
| Gomez | Brighton | £5.1m | Fulham | Away | MID |
| Calvert-Lewin | Leeds | £6.5m | Aston Villa | Away | FWD |
| Barry | Everton | £5.6m | Sunderland | Home | FWD |
| Haaland | Man City | £15.7m | Newcastle | Away | FWD |

Availability flags come from the local data and may be stale. The Transfers screen does not show the starting XI, bench order or captaincy, so the simulator chooses its own.

## Simulate this squad

```sh
python3 simulate_points.py --gameweek 17
python3 build_report.py
```

To evaluate a specific selection, pass `--starting-xi`, `--bench-order`, `--captain` and `--vice-captain` to `simulate_points.py`.
