# Agent 1 — topics 01–03 (cooking-together, teamwork-office, shopping)

All photos are real photographs from Pexels, used under the Pexels License (free for
commercial and non-commercial use, no attribution required — attribution given here as
courtesy). Unsplash's napi returned 403 (bot challenge) and Wikimedia/Openverse mostly
returned unsuitable or thumb-only results, so Pexels was the working source.

| file | topic | one-line scene description | author | license | source page URL | original download URL |
|---|---|---|---|---|---|---|
| 01-cooking-together-a.jpg | 01 cooking-together | Family of four (mum, dad, girl, boy) assembling breakfast at a white marble kitchen island in soft morning light | August de Richelieu | Pexels License | https://www.pexels.com/photo/family-making-breakfast-in-the-kitchen-4259198/ | https://images.pexels.com/photos/4259198/pexels-photo-4259198.jpeg?auto=compress&cs=tinysrgb&w=2400 |
| 01-cooking-together-b.jpg | 01 cooking-together | Family of four in aprons (grandmother, dad, teen boy, toddler) baking with flour, eggs and mixing bowls in a granite home kitchen | Los Muertos Crew (@cristian-rojas) | Pexels License | https://www.pexels.com/photo/group-of-people-preparing-food-in-a-kitchen-8064885/ | https://images.pexels.com/photos/8064885/pexels-photo-8064885.jpeg?auto=compress&cs=tinysrgb&w=2400 |
| 02-teamwork-office-a.jpg | 02 teamwork-office | Four colleagues around a white table with laptop, papers and notes in a bright skylit office, discussing | Yan Krukau | Pexels License | https://www.pexels.com/photo/group-of-men-and-women-looking-at-a-laptop-and-working-together-7693730/ | https://images.pexels.com/photos/7693730/pexels-photo-7693730.jpeg?auto=compress&cs=tinysrgb&w=2400 |
| 02-teamwork-office-b.jpg | 02 teamwork-office | Three colleagues at a desk in a glass-partitioned office: one on a phone, two looking at a laptop | Yan Krukau | Pexels License | https://www.pexels.com/photo/colleagues-working-together-7793697/ | https://images.pexels.com/photos/7793697/pexels-photo-7793697.jpeg?auto=compress&cs=tinysrgb&w=2400 |
| 03-shopping-a.jpg | 03 shopping | Outdoor street market: a woman vendor wraps a green fruit for a male customer at a produce stall under blue tarps | Denniz Futalan | Pexels License | https://www.pexels.com/photo/man-buying-vegetables-from-street-vendor-12394058/ | https://images.pexels.com/photos/12394058/pexels-photo-12394058.jpeg?auto=compress&cs=tinysrgb&w=2400 |
| 03-shopping-b.jpg | 03 shopping | Young couple in a supermarket produce aisle: he pushes the trolley, she (in hijab) holds a phone and picks an avocado | Jack Sparrow | Pexels License | https://www.pexels.com/photo/couple-buying-groceries-at-a-supermarket-4199115/ | https://images.pexels.com/photos/4199115/pexels-photo-4199115.jpeg?auto=compress&cs=tinysrgb&w=2400 |

## Queries used
- WebSearch (Pexels): "pexels.com photo family cooking together kitchen"; "pexels.com photo colleagues working together office laptop meeting"; "pexels.com photo team brainstorming office table chart discussion"; "pexels.com photo people shopping market stall vendor vegetables"; "pexels.com photo woman buying fruit from market vendor smile"; "pexels.com photo couple grocery shopping basket supermarket aisle"; "pexels.com photo greengrocer shopkeeper customer buying vegetables shop"; "pexels.com photo woman choosing vegetables supermarket basket side view".
- Openverse API: "cooking together", "market stall shopping", "team meeting office" (Wikimedia/StockSnap; mostly rejected — thumbs under 1920 or off-topic).
- Unsplash napi: blocked (HTTP 403).

## Processing
Each source downloaded at w=2400 from images.pexels.com, then with macOS sips: convert to
JPEG → resampleHeightWidthMax 2400 → center-crop to 1920x1280 → JPEG quality 83.
All finals verified 1920x1280 and < 600 KB; md5 unique across the six.
