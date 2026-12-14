#!/usr/bin/env python3
"""Hypixel SkyBlock Bazaar analyser (read-only, no API key). See README.md.

  python bazaar_analyser.py plan  --capital 10m              # best portfolio for your bankroll
  python bazaar_analyser.py grow  --capital 10m --target 300m # compounding simulation
  python bazaar_analyser.py trend ENCHANTED_DIAMOND           # 7-day price/volume trend
  python bazaar_analyser.py flips | crafts | item <ID>        # quick scans
"""
from bz.cli import main

if __name__ == "__main__":
    main()
