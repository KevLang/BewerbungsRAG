import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from src.heizlast import MAX_VISION_IMAGE_BYTES, VisionImage, analyze_plan, calculate_project, get_climate_data
from src.heizlast import (
    _apply_climate_data,
    _load_climate_data,
    _merge_extracted_payloads,
    _merge_room_candidates,
    _normalize_project,
    _pil_to_vision_image,
    _render_pdf,
    _to_float,
    _vision_batches,
)
from src.mammouth import MammouthAPIError


class HeatLoadCalculationTest(unittest.TestCase):
    def test_to_float_keeps_dot_and_comma_decimals(self):
        self.assertEqual(_to_float("37.47"), 37.47)
        self.assertEqual(_to_float("37,47"), 37.47)
        self.assertEqual(_to_float("1.234,50"), 1234.5)

    def test_transmission_loss_for_outside_wall(self):
        project = {
            "building": {
                "outside_temperature_c": -10,
                "thermal_bridge_u": 0.1,
                "ventilation_enabled": False,
            },
            "rooms": [
                {
                    "id": "room-1",
                    "name": "Wohnen",
                    "area_m2": 20,
                    "volume_m3": 50,
                    "indoor_temperature_c": 20,
                    "components": [
                        {
                            "id": "wall-1",
                            "type": "AW",
                            "area_m2": 10,
                            "boundary": "outside",
                            "u_value": 0.24,
                            "thermal_bridge_u": 0.1,
                        }
                    ],
                }
            ],
        }

        result = calculate_project(project)

        self.assertEqual(result["summary"]["transmission_w"], 102)
        self.assertEqual(result["summary"]["norm_heat_load_w"], 102)
        self.assertEqual(result["rooms"][0]["specific_w_m2"], 5.1)

    def test_ventilation_can_be_enabled(self):
        project = {
            "building": {
                "outside_temperature_c": 0,
                "ventilation_enabled": True,
                "n50_h": 6,
                "shielding_coefficient": 0.02,
                "height_correction": 1.0,
            },
            "rooms": [
                {
                    "id": "room-1",
                    "name": "Bad",
                    "area_m2": 10,
                    "volume_m3": 25,
                    "indoor_temperature_c": 20,
                    "min_air_change_h": 0.5,
                    "components": [],
                }
            ],
        }

        result = calculate_project(project)

        self.assertEqual(result["summary"]["transmission_w"], 0)
        self.assertGreater(result["summary"]["ventilation_w"], 0)
        self.assertEqual(result["rooms"][0]["ventilation"]["thermal_flow_m3h"], 12.5)

    def test_mechanical_ventilation_does_not_compare_against_minimum_flow(self):
        project = {
            "building": {
                "outside_temperature_c": -10,
                "ventilation_enabled": True,
                "n50_h": 0,
                "shielding_coefficient": 0,
            },
            "rooms": [
                {
                    "id": "room-1",
                    "name": "Wohnen",
                    "volume_m3": 100,
                    "indoor_temperature_c": 20,
                    "min_air_change_h": 1.0,
                    "mechanical_supply_m3h": 20,
                    "components": [],
                }
            ],
        }

        result = calculate_project(project)

        self.assertEqual(result["rooms"][0]["ventilation"]["thermal_flow_m3h"], 20)
        self.assertEqual(result["summary"]["ventilation_w"], 204)

    def test_ground_loss_uses_din_ground_factors_without_thermal_bridge_addition(self):
        project = {
            "building": {
                "outside_temperature_c": -10,
                "annual_mean_temperature_c": 10,
                "thermal_bridge_u": 0.1,
                "groundwater_factor": 1.0,
                "ventilation_enabled": False,
            },
            "rooms": [
                {
                    "id": "room-1",
                    "name": "Keller",
                    "area_m2": 10,
                    "volume_m3": 25,
                    "indoor_temperature_c": 20,
                    "components": [
                        {
                            "id": "floor-1",
                            "type": "BE",
                            "boundary": "ground",
                            "area_m2": 10,
                            "u_value": 0.24,
                        }
                    ],
                }
            ],
        }

        result = calculate_project(project)
        component = result["rooms"][0]["components"][0]

        self.assertEqual(component["corrected_u_w_m2k"], 0.24)
        self.assertEqual(component["temperature_factor"], 0.483)
        self.assertEqual(component["heat_loss_w"], 35)

    def test_additional_heatup_is_included_in_building_summary(self):
        project = {
            "building": {"outside_temperature_c": -10, "ventilation_enabled": False},
            "rooms": [
                {
                    "id": "room-1",
                    "name": "Wohnen",
                    "area_m2": 10,
                    "volume_m3": 25,
                    "indoor_temperature_c": 20,
                    "additional_heatup_w": 150,
                    "components": [],
                }
            ],
        }

        result = calculate_project(project)

        self.assertEqual(result["rooms"][0]["norm_heat_load_w"], 150)
        self.assertEqual(result["summary"]["additional_heatup_w"], 150)
        self.assertEqual(result["summary"]["norm_heat_load_w"], 150)

    def test_plan_images_are_compressed_for_vision_requests(self):
        image = Image.effect_noise((3000, 1800), 100).convert("RGB")

        result = _pil_to_vision_image(image, "Testplan")

        self.assertTrue(result.data_url.startswith("data:image/jpeg;base64,"))
        self.assertLessEqual(result.byte_size, MAX_VISION_IMAGE_BYTES)
        self.assertLessEqual(max(result.width_px, result.height_px), 4200)

    def test_vision_batches_keep_requests_small(self):
        image = Image.effect_noise((2400, 1400), 80).convert("RGB")
        prepared = [_pil_to_vision_image(image, f"Seite {index}") for index in range(3)]

        batches = _vision_batches(prepared)

        self.assertGreaterEqual(len(batches), 1)
        self.assertEqual(sum(len(batch) for batch in batches), 3)

    def test_pdf_room_candidates_replace_floor_placeholders_and_exclude_garage(self):
        project = {
            "building": {"outside_temperature_c": -10, "thermal_bridge_u": 0.1},
            "rooms": [],
        }
        extracted = [
            {
                "rooms": [
                    {"floor": "Erdgeschoss", "name": "Raum", "area_m2": 0},
                    {"floor": "Erdgeschoss", "name": "Garage", "area_m2": 40},
                ]
            }
        ]
        candidates = [
            {
                "floor": "Erdgeschoss",
                "name": "Essen/Wohnen",
                "room_type": "Wohnen",
                "area_m2": 37.47,
                "height_m": 2.5,
                "volume_m3": 93.68,
                "components": [],
            }
        ]

        merged, notes = _merge_room_candidates(project, extracted, candidates)

        self.assertEqual(len(merged["rooms"]), 1)
        self.assertEqual(merged["rooms"][0]["name"], "Essen/Wohnen")
        self.assertGreater(len(merged["rooms"][0]["components"]), 0)
        self.assertTrue(any("PDF-Textlayer" in note for note in notes))

    def test_analysis_project_name_updates_visible_project_title(self):
        project = {
            "title": "Neue Heizlastberechnung",
            "building": {"project_name": "Neue Heizlastberechnung"},
            "rooms": [],
        }
        extracted = [{"building": {"project_name": "BV Musterweg 4"}}]

        merged, _ = _merge_extracted_payloads(project, extracted)

        self.assertEqual(merged["title"], "BV Musterweg 4")

    def test_climate_csv_values_are_applied_by_postal_code(self):
        project = {
            "building": {
                "postal_code": "33611",
                "outside_temperature_c": -13.7,
                "annual_mean_temperature_c": 8.8,
            },
            "rooms": [],
        }

        entry = _apply_climate_data(project)

        self.assertIsNotNone(entry)
        self.assertEqual(project["building"]["city"], "Bielefeld")
        self.assertEqual(project["building"]["outside_temperature_c"], -9.7)
        self.assertEqual(project["building"]["annual_mean_temperature_c"], 10.2)
        self.assertEqual(project["building"]["climate_altitude_m"], 105.0)
        self.assertEqual(project["building"]["climate_zone"], "6")

    def test_climate_lookup_returns_norm_outside_temperature_for_86479(self):
        climate = get_climate_data("86479")

        self.assertEqual(climate["city"], "Aichen")
        self.assertEqual(climate["outside_temperature_c"], -13.7)
        self.assertEqual(climate["annual_mean_temperature_c"], 8.8)

    def test_climate_loader_falls_back_when_configured_data_dir_has_no_csv(self):
        with (
            patch("src.heizlast.get_settings", return_value=SimpleNamespace(data_dir=Path("missing-data-dir"))),
            patch("src.heizlast._CLIMATE_DATA_CACHE_SIGNATURE", None),
            patch("src.heizlast._CLIMATE_DATA_CACHE_ROWS", {}),
        ):
            rows = _load_climate_data()

        self.assertEqual(rows["86479"]["outside_temperature_c"], -13.7)

    def test_analysis_climate_values_override_model_temperature(self):
        project = {
            "title": "Neue Heizlastberechnung",
            "building": {"project_name": "Neue Heizlastberechnung"},
            "rooms": [],
        }
        extracted = [
            {
                "building": {
                    "address": "Musterweg 4",
                    "postal_code": "86479",
                    "customer": "Musterkunde",
                    "outside_temperature_c": -16,
                }
            }
        ]

        merged, _ = _merge_extracted_payloads(project, extracted)

        self.assertEqual(merged["building"]["outside_temperature_c"], -13.7)
        self.assertEqual(merged["building"]["annual_mean_temperature_c"], 8.8)

    def test_normalize_project_replaces_stale_ai_climate_value_with_csv(self):
        project = {
            "title": "Aichen Test",
            "building": {
                "project_name": "Aichen Test",
                "postal_code": "86479",
                "outside_temperature_c": -16,
                "annual_mean_temperature_c": 6.5,
            },
            "rooms": [],
        }

        normalized = _normalize_project(project)

        self.assertEqual(normalized["building"]["outside_temperature_c"], -13.7)
        self.assertEqual(normalized["building"]["annual_mean_temperature_c"], 8.8)
        self.assertEqual(normalized["building"]["climate_data_source"], "bwp_klimadaten.csv")

    def test_normalize_project_sorts_rooms_by_floor(self):
        project = {
            "title": "Sortierung",
            "building": {"project_name": "Sortierung"},
            "rooms": [
                {"floor": "Dachgeschoss", "name": "Studio"},
                {"floor": "Erdgeschoss", "name": "Wohnen"},
                {"floor": "2. OG", "name": "Kind"},
                {"floor": "Untergeschoss", "name": "Keller"},
                {"floor": "1. Obergeschoss", "name": "Schlafen"},
                {"floor": "Nicht zugeordnet", "name": "Reserve"},
            ],
        }

        normalized = _normalize_project(project)

        self.assertEqual(
            [room["name"] for room in normalized["rooms"]],
            ["Keller", "Wohnen", "Schlafen", "Kind", "Studio", "Reserve"],
        )

    def test_analysis_climate_csv_values_override_model_managed_fields(self):
        project = {
            "title": "Neue Heizlastberechnung",
            "building": {"project_name": "Neue Heizlastberechnung"},
            "rooms": [],
        }
        extracted = [
            {
                "building": {
                    "postal_code": "33611",
                    "city": "Falscher Ort",
                    "outside_temperature_c": -16,
                    "annual_mean_temperature_c": 6.5,
                    "heating_period_mean_temperature_c": 4.2,
                    "climate_zone": "AI",
                }
            }
        ]

        merged, _ = _merge_extracted_payloads(project, extracted)

        self.assertEqual(merged["building"]["city"], "Bielefeld")
        self.assertEqual(merged["building"]["outside_temperature_c"], -9.7)
        self.assertEqual(merged["building"]["annual_mean_temperature_c"], 10.2)
        self.assertEqual(merged["building"]["heating_period_mean_temperature_c"], 4.2)
        self.assertEqual(merged["building"]["climate_zone"], "6")

    def test_analysis_keeps_model_climate_values_without_csv_match(self):
        project = {
            "title": "Neue Heizlastberechnung",
            "building": {"project_name": "Neue Heizlastberechnung"},
            "rooms": [],
        }
        extracted = [
            {
                "building": {
                    "postal_code": "00000",
                    "city": "Planstadt",
                    "outside_temperature_c": -16,
                    "annual_mean_temperature_c": 6.5,
                    "climate_zone": "AI",
                }
            }
        ]

        with patch("src.heizlast._load_climate_data", return_value={}):
            merged, _ = _merge_extracted_payloads(project, extracted)

        self.assertEqual(merged["building"]["city"], "Planstadt")
        self.assertEqual(merged["building"]["outside_temperature_c"], -16)
        self.assertEqual(merged["building"]["annual_mean_temperature_c"], 6.5)
        self.assertEqual(merged["building"]["climate_zone"], "AI")

    def test_analysis_title_uses_address_postal_code_and_customer(self):
        project = {
            "title": "Neue Heizlastberechnung",
            "building": {"project_name": "Neue Heizlastberechnung"},
            "rooms": [],
        }
        extracted = [
            {
                "building": {
                    "address": "Musterweg 4",
                    "postal_code": "33611",
                    "customer": "Musterkunde",
                }
            }
        ]

        merged, _ = _merge_extracted_payloads(project, extracted)

        self.assertEqual(merged["title"], "Musterweg 4, 33611, Musterkunde")
        self.assertEqual(merged["building"]["project_name"], "Musterweg 4, 33611, Musterkunde")
        self.assertEqual(merged["building"]["outside_temperature_c"], -9.7)
        self.assertEqual(merged["building"]["annual_mean_temperature_c"], 10.2)

    def test_invalid_pdf_returns_readable_error(self):
        with patch("src.heizlast.pdfium.PdfDocument", side_effect=Exception("broken pdf")):
            with self.assertRaisesRegex(ValueError, "PDF konnte nicht gelesen"):
                _render_pdf(Path("broken.pdf"), "broken.pdf")

    def test_analyze_plan_falls_back_on_transient_gateway_error(self):
        project = {
            "id": "hl_1",
            "username": "heizlast",
            "title": "Test",
            "building": {"project_name": "Test"},
            "rooms": [],
            "manual_context": "",
            "rag_context": "",
            "selected_model": "gemini-3.1-pro-preview",
            "plan_files": [],
            "extraction": {},
        }
        image = VisionImage("Plan, Seite 1", "data:image/jpeg;base64,AA==", 2, 100, 100)

        with (
            patch("src.heizlast.get_project", return_value=project),
            patch("src.heizlast.get_settings", return_value=SimpleNamespace(mammouth_vision_model="gpt-4o")),
            patch("src.heizlast._save_plan_uploads", return_value=([{"file": "plan.pdf"}], [image], [], [])),
            patch("src.heizlast._replace_project", side_effect=lambda username, next_project: next_project),
            patch("src.heizlast.resolve_heatload_model_id", side_effect=lambda requested: requested),
            patch(
                "src.heizlast._analyze_vision_batch",
                side_effect=[MammouthAPIError(502, "bad gateway", transient=True), ("{}", {"rooms": []})],
            ) as analyze_batch,
        ):
            result = analyze_plan(
                "heizlast",
                "hl_1",
                [object()],
                selected_model="gemini-3.1-pro-preview",
            )

        self.assertEqual(analyze_batch.call_args_list[0].args[4], "gemini-3.1-pro-preview")
        self.assertEqual(analyze_batch.call_args_list[1].args[4], "gpt-4o")
        self.assertEqual(result["selected_model"], "gpt-4o")
        self.assertTrue(any("vorübergehend nicht erreichbar" in note for note in result["extraction"]["notes"]))


if __name__ == "__main__":
    unittest.main()
