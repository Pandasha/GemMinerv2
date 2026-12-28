# Panda-Gem Mining-v2Python

**[Illustrated Gem Mining guide](Panda-Gem-Mining-v1.1.pdf)** · PDF · 8 pages · v1.1

Mine Al Kharid gems with three banking routes or powermining in BotWithUs V2.

**[Download gem_miner.py](gem_miner.py?raw=true)** · Windows · Mining 20+ · One Python file · v1.1

## Install

1. Download the file above. If your browser opens the code, press **Ctrl+S** and save it as `gem_miner.py`.
2. Press **Win+R**, paste `%USERPROFILE%\.botwithus\scripts\python` and press **Enter**.
3. Copy `gem_miner.py` into that folder. Check that the filename doesn't end in `.txt`.
4. In BotWithUs V2, open the script list and launch **Panda-Gem Mining-v2Python**. The Al Kharid mining window opens with four choices.

## Quick start

1. Open a bank and set withdrawals to **Item**. Leave room for supplies and at least one free slot for gems.
2. Put the items listed below on an action bar. Choose a method and press **Start**.
3. Use **Pause** to change methods, **Resume** to continue, or close the window to stop.

## Choose a method

The three banking methods take uncut sapphires, emeralds and rubies to **Burthorpe**. Your choice determines how you get back to the uncommon gem rocks.

| Method | Route to the rocks | Teleport item on an action bar |
| --- | --- | --- |
| **Return by Al Kharid lodestone** | Teleport to Al Kharid and walk north. | None |
| **Return by Archaeology journal** | Teleport to the Archaeology Guild and walk to the rocks. | Archaeology journal |
| **Powermining** | Travel via the Al Kharid lodestone, then stay at the rocks. | None |
| **Return by mystical sand seed** | Plant the seed to teleport to the Garden of Kharid, then walk to the rocks. | Mystical sand seed |

> [!WARNING]
> **Powermining drops gems.** Start with no loose sapphires, emeralds or rubies, cut or uncut. The miner fills your gem bag first if you have one. It cuts overflow when your Crafting level allows, then drops it. Gems you can't cut are dropped uncut. Without a bag, all mined gems are treated as overflow.

## Requirements

- **BotWithUs V2 on Windows** with navigation enabled.
- **20 Mining** and a usable pickaxe equipped or on your tool belt.
- **Burthorpe lodestone** for banking. Unlock the **Al Kharid lodestone** for the lodestone and powermining methods.
- **Journal or seed routes** require the corresponding teleport item in your bank or backpack and access to its teleport.

## Action bar setup

Drag each required item from your backpack onto an action bar before starting. You can bank it again afterward. The miner withdraws the items it needs.

| Item | When to add it | Action |
| --- | --- | --- |
| Gem bag or upgraded gem bag | Every method if you have one in your bank or backpack | **Fill** |
| Archaeology journal | Journal route only | **Teleport** |
| Mystical sand seed | Sand seed route only | **Plant** |

The gem bag is optional. If both versions are in the bank and you're carrying neither, the miner takes the upgraded one. Put that version on the bar. If you have no bag, the miner uses your backpack.

**Seeing “Check setup”?** Read the message under it, fix the missing item, action bar slot or bank setting, then press **Resume**.
