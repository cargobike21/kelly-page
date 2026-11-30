self.P25XAwardsDef = {
  "defId": "p25x-awards",
  "version": 1,
  "released": "2026-11-08",
  "tz": "+10:00",
  "peer": {
    "repeaterPattern": "^VK\\dR[A-Z]{2}$",
    "clubCalls": [
      "VK4RBX"
    ],
    "notCalls": [
      "P25X",
      "KELLY"
    ],
    "gatewayIds": [
      "5059999",
      "0000001"
    ],
    "tierFloor": {
      "self": [
        "verified",
        "probable"
      ],
      "gateway": [
        "verified"
      ],
      "p25x": [
        "verified"
      ]
    }
  },
  "derive": {
    "minOverS": 2,
    "sessionGapS": 120,
    "replyGapS": 30,
    "minTalkS": 5,
    "hubSite": "P25X",
    "talkgroups": [
      1
    ],
    "netDefaultMin": 60,
    "roundMin": 4,
    "roundWindowMin": 30,
    "introDays": 7,
    "welcomeDays": 14,
    "twomodeDays": 7,
    "cqHunterHours": 24,
    "twoway": {
      "hows": [
        "dm",
        "ack",
        "path-return",
        "discover",
        "chan-reply",
        "gp-qsl",
        "token"
      ],
      "chanReplyMatches": 1
    }
  },
  "tierNames": [
    "Bronze",
    "Silver",
    "Gold",
    "Platinum",
    "Diamond"
  ],
  "awards": [
    {
      "id": "p25.ignition",
      "v": 1,
      "name": "Ignition",
      "desc": "Your first two-way P25 contact with another ham on the network.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "qso",
        "measure": "exists"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        }
      ],
      "cert": {
        "theme": "rocket-launch"
      },
      "status": "active",
      "ruleHash": "61b87948e052e9c19f1c65d54c95aa4f0fb10c5ac9db215b3ae643864d90e971"
    },
    {
      "id": "p25.contact",
      "v": 1,
      "name": "Contact",
      "desc": "Two-way P25 contacts with different hams.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "qso",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 10
        },
        {
          "t": 3,
          "n": 25
        },
        {
          "t": 4,
          "n": 50
        },
        {
          "t": 5,
          "n": 100
        }
      ],
      "cert": {
        "theme": "binary-star"
      },
      "status": "active",
      "ruleHash": "0e47ca94671c6bd63653379bbcc3b12a32c1dbec7ceb9b7e6855c43eefaa5d5b"
    },
    {
      "id": "p25.regular",
      "v": 1,
      "name": "Regular",
      "desc": "Days on which you had at least one P25 contact (any days, not a streak).",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "qso",
        "measure": "distinct",
        "field": "day"
      },
      "tiers": [
        {
          "t": 1,
          "n": 7
        },
        {
          "t": 2,
          "n": 30
        },
        {
          "t": 3,
          "n": 100
        }
      ],
      "cert": {
        "theme": "pulsar"
      },
      "status": "active",
      "ruleHash": "b5f6d63c0f2fcd6e79bd1f95f522e63a5a5a913a69d46f6321af6628798c59d9"
    },
    {
      "id": "p25.net",
      "v": 1,
      "name": "Net Regular",
      "desc": "Listed nets you took part in.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "net",
        "measure": "count"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 20
        },
        {
          "t": 4,
          "n": 52
        }
      ],
      "cert": {
        "theme": "orbital-rings"
      },
      "status": "active",
      "ruleHash": "a976d4c5d1b181656453cadeb515a14a2dd575ccb5b1bf56cf8d941ef468d962"
    },
    {
      "id": "p25.roundtable",
      "v": 1,
      "name": "Round Table",
      "desc": "Join a round table: four or more hams taking turns in one conversation.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "round",
        "measure": "count"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 10
        }
      ],
      "cert": {
        "theme": "constellation"
      },
      "status": "active",
      "ruleHash": "64c0d1752cb310b72117a80801ddc832be32781d46f396291ea3ff642326286b"
    },
    {
      "id": "p25.across",
      "v": 1,
      "name": "Across the Network",
      "desc": "Contacts with hams on different repeater sites (the hub does not count).",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "qso",
        "measure": "distinct",
        "field": "peerSite",
        "where": {
          "cross": true
        }
      },
      "tiers": [
        {
          "t": 1,
          "n": 2
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 10
        }
      ],
      "cert": {
        "theme": "wormhole"
      },
      "status": "active",
      "ruleHash": "202eaf2e4ff05e277ffb0b05fd256a26b60d3398a895094ff3d9412c022a7cce"
    },
    {
      "id": "p25.ragchew",
      "v": 1,
      "name": "Rag Chew",
      "desc": "Your longest conversation with one ham, in minutes.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "qso",
        "measure": "max",
        "field": "span",
        "unit": "min"
      },
      "tiers": [
        {
          "t": 1,
          "n": 15
        },
        {
          "t": 2,
          "n": 30
        },
        {
          "t": 3,
          "n": 60
        }
      ],
      "cert": {
        "theme": "star-trails"
      },
      "status": "active",
      "ruleHash": "76e2a0d15e06df5e848f534e7f6064936c9b5d7afbe7cc258991cd055acef9c1"
    },
    {
      "id": "p25.tg",
      "v": 1,
      "name": "Talkgroup Explorer",
      "desc": "Contacts on different listed talkgroups.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "qso",
        "measure": "distinct",
        "field": "tg",
        "where": {
          "listedTg": true
        }
      },
      "tiers": [
        {
          "t": 1,
          "n": 3
        },
        {
          "t": 2,
          "n": 6
        }
      ],
      "cert": {
        "theme": "planetary-system"
      },
      "status": "active",
      "ruleHash": "b27a54895073a2ef6bd0bc5354266af5c3ac3782bee383ac71ce9d28ab5074aa"
    },
    {
      "id": "p25.matchmaker",
      "v": 1,
      "name": "Matchmaker",
      "desc": "Introduce two hams you know who had not talked before, and see them talk.",
      "group": "p25",
      "source": "p25",
      "verify": "p25x",
      "rule": {
        "stream": "intro",
        "measure": "distinct",
        "field": "pair"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 15
        }
      ],
      "cert": {
        "theme": "gravitational-lens"
      },
      "status": "active",
      "ruleHash": "f05b4b59ce3a826a2430c651ff25dfd88b198ae8933b69537711330065b8d0e6"
    },
    {
      "id": "mesh.spotter",
      "v": 1,
      "name": "Ham Spotter",
      "desc": "Different hams heard on the mesh (one way).",
      "group": "mesh",
      "source": "mesh",
      "verify": "self",
      "rule": {
        "stream": "mesh.heard",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 5
        },
        {
          "t": 2,
          "n": 10
        },
        {
          "t": 3,
          "n": 50
        },
        {
          "t": 4,
          "n": 150
        }
      ],
      "cert": {
        "theme": "radio-telescope"
      },
      "status": "active",
      "ruleHash": "49219ba81e28371f41f7598b586b9df3367767802c9e114837feeabc745a91db"
    },
    {
      "id": "mesh.dx",
      "v": 1,
      "name": "Mesh DX",
      "desc": "Your longest direct (no hops) mesh reception from a ham, in km.",
      "group": "mesh",
      "source": "mesh",
      "verify": "self",
      "rule": {
        "stream": "mesh.heard",
        "measure": "max",
        "field": "km",
        "unit": "km",
        "where": {
          "hops": 0
        }
      },
      "tiers": [
        {
          "t": 1,
          "n": 10
        },
        {
          "t": 2,
          "n": 25
        },
        {
          "t": 3,
          "n": 50
        },
        {
          "t": 4,
          "n": 100
        },
        {
          "t": 5,
          "n": 200
        }
      ],
      "cert": {
        "theme": "deep-field"
      },
      "status": "active",
      "ruleHash": "82d8e2c5e753e6fe456c69cd713e4e178038093fba8ff4ef88e4f0513770a034"
    },
    {
      "id": "mesh.contact",
      "v": 1,
      "name": "Mesh Contact",
      "desc": "Hams you have proved a two-way mesh contact with.",
      "group": "mesh",
      "source": "mesh",
      "verify": "self",
      "rule": {
        "stream": "mesh.twoway",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 10
        },
        {
          "t": 4,
          "n": 25
        },
        {
          "t": 5,
          "n": 50
        }
      ],
      "cert": {
        "theme": "comet"
      },
      "status": "active",
      "ruleHash": "975456d8bb97c7e4136dc2feff16bf5979666292b473f880af9fba14b9e119f1"
    },
    {
      "id": "mesh.cqhunter",
      "v": 1,
      "name": "CQ Hunter",
      "desc": "Answer a ham's CQ and complete a two-way within a day.",
      "group": "mesh",
      "source": "mesh",
      "verify": "self",
      "rule": {
        "stream": "cqhunt",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 10
        }
      ],
      "cert": {
        "theme": "aurora"
      },
      "status": "active",
      "ruleHash": "eda96541899cd7e11264a150c577a2ac0955f19641e57726d95e2848a042c10f"
    },
    {
      "id": "mesh.grids",
      "v": 1,
      "name": "Grid Neighbours",
      "desc": "Two-way mesh contacts in different 4-character grid squares.",
      "group": "mesh",
      "source": "mesh",
      "verify": "self",
      "rule": {
        "stream": "mesh.twoway",
        "measure": "distinct",
        "field": "grid",
        "slice": 4
      },
      "tiers": [
        {
          "t": 1,
          "n": 3
        },
        {
          "t": 2,
          "n": 6
        },
        {
          "t": 3,
          "n": 15
        }
      ],
      "cert": {
        "theme": "lunar-map"
      },
      "status": "active",
      "ruleHash": "947b417dff430068333be0558f27056f1923542a776d7c7e391f10b944d213c8"
    },
    {
      "id": "gold.packet",
      "v": 1,
      "name": "Golden Packet",
      "desc": "A checked long-distance two-way over LoRa (Golden Call). Your best credited distance, in km.",
      "group": "gold",
      "source": "mesh",
      "verify": "gateway",
      "rule": {
        "stream": "gp.golden",
        "measure": "max",
        "field": "km",
        "unit": "km"
      },
      "tiers": [
        {
          "t": 1,
          "n": 20
        },
        {
          "t": 2,
          "n": 50
        },
        {
          "t": 3,
          "n": 100
        },
        {
          "t": 4,
          "n": 200
        }
      ],
      "cert": {
        "theme": "solar-corona"
      },
      "status": "active",
      "ruleHash": "a7679a8e37ab3876d76b64035c27153055f48b1551cef1c61729fdebe4651cd4"
    },
    {
      "id": "gold.holder",
      "v": 1,
      "name": "Golden Packet Keeper",
      "desc": "Hams who handed you the Golden Packet token.",
      "group": "gold",
      "source": "mesh",
      "verify": "gateway",
      "rule": {
        "stream": "tok.handoff",
        "measure": "distinctPeers",
        "where": {
          "dir": "in"
        }
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        }
      ],
      "cert": {
        "theme": "golden-record"
      },
      "status": "active",
      "ruleHash": "cc18a39fc07e1008a171ed7e02922e314c78d9a8a3b7e2333298c702613f52b9"
    },
    {
      "id": "gold.giver",
      "v": 1,
      "name": "Pass It On",
      "desc": "Hams you handed the Golden Packet token to.",
      "group": "gold",
      "source": "mesh",
      "verify": "gateway",
      "rule": {
        "stream": "tok.handoff",
        "measure": "distinctPeers",
        "where": {
          "dir": "out"
        }
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 15
        }
      ],
      "cert": {
        "theme": "relay-satellite"
      },
      "status": "active",
      "ruleHash": "4d98949830cad625ec0a47de2b41732e0a03e0c11cdf39aa900b2a099d410247"
    },
    {
      "id": "cross.welcome",
      "v": 1,
      "name": "Welcome Wagon",
      "desc": "Make contact with a newcomer within 14 days of their first appearance.",
      "group": "cross",
      "source": "both",
      "verify": "self",
      "rule": {
        "stream": "welcome",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 20
        }
      ],
      "cert": {
        "theme": "docking-station"
      },
      "status": "active",
      "ruleHash": "00cd3372b912548e70a43c4df855decee770d468337567a633ef5969335e1e03"
    },
    {
      "id": "cross.twoworlds",
      "v": 1,
      "name": "Two Worlds",
      "desc": "Contact the same ham on P25 and on the mesh within a week.",
      "group": "cross",
      "source": "both",
      "verify": "gateway",
      "rule": {
        "stream": "twomode",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 5
        },
        {
          "t": 3,
          "n": 15
        }
      ],
      "cert": {
        "theme": "eclipse"
      },
      "status": "active",
      "ruleHash": "abc0da07ad5277c5d9eb3f5b9c5f527725ed094e4fa03b41fdc870a31ce2d8d2"
    },
    {
      "id": "cross.bridge",
      "v": 1,
      "name": "Bridge Builder",
      "desc": "Bridged messages between mesh and P25 that were answered across the bridge.",
      "group": "cross",
      "source": "both",
      "verify": "gateway",
      "rule": {
        "stream": "bridge.answered",
        "measure": "distinctPeers"
      },
      "tiers": [
        {
          "t": 1,
          "n": 1
        },
        {
          "t": 2,
          "n": 10
        }
      ],
      "cert": {
        "theme": "lagrange-point"
      },
      "status": "active",
      "ruleHash": "d44285ffd243446c1c71e3d47ac9134e0fa822978c59f2fece01563927829c72"
    }
  ],
  "migrations": {
    "kellyS2": {
      "map": {
        "ham5": [
          "mesh.spotter",
          1
        ],
        "n10": [
          "mesh.spotter",
          2
        ],
        "n50": [
          "mesh.spotter",
          3
        ],
        "n150": [
          "mesh.spotter",
          4
        ],
        "dx10": [
          "mesh.dx",
          1
        ],
        "dx25": [
          "mesh.dx",
          2
        ],
        "dx50": [
          "mesh.dx",
          3
        ],
        "dx100": [
          "mesh.dx",
          4
        ],
        "dx200": [
          "mesh.dx",
          5
        ],
        "shake": [
          "mesh.contact",
          1
        ],
        "qso": [
          "mesh.contact",
          1
        ],
        "social": [
          "mesh.contact",
          2
        ],
        "mutual10": [
          "mesh.contact",
          3
        ],
        "mutual25": [
          "mesh.contact",
          4
        ],
        "mutual50": [
          "mesh.contact",
          5
        ],
        "hunt": [
          "mesh.cqhunter",
          1
        ],
        "hunt10": [
          "mesh.cqhunter",
          2
        ],
        "grid3": [
          "mesh.grids",
          1
        ],
        "grid6": [
          "mesh.grids",
          2
        ],
        "welcome": [
          "cross.welcome",
          1
        ],
        "welcome5": [
          "cross.welcome",
          2
        ],
        "holder": [
          "gold.holder",
          1
        ],
        "giver": [
          "gold.giver",
          1
        ]
      },
      "classic": [
        "gold",
        "gold25",
        "gold50",
        "gold100",
        "goldshake",
        "bridge",
        "qso10"
      ]
    }
  }
}
;
