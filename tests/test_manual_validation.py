import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.validate import manual


class ManualValidationTest(TestCase):
    def score(self, folder, *, wrong_point=False):
        key = Path(folder) / 'key.csv'
        review = Path(folder) / 'review.csv'
        locations = [(f'BOS-R{i:03}', f'70.{i:02}', '41.1', str(i % 2)) for i in range(1, 51)]
        with key.open('w', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['id', 'longitude', 'latitude', 'predicted_loss'])
            writer.writerows(locations)
        with review.open('w', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['id', 'longitude', 'latitude', 'reference_loss', 'image_dates', 'image_source'])
            for point, longitude, latitude, label in locations:
                wrong_latitude = '41.11' if wrong_point and point == 'BOS-R001' else '41.1000'
                writer.writerow([point, longitude, wrong_latitude, label, '2018-08-01,2025-08-01', 'Dated imagery'])
        return manual(review, key)

    def test_identical_ids_from_different_locations_cannot_be_joined(self):
        with TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, 'coordinates.*BOS-R001'):
            self.score(folder, wrong_point=True)

    def test_equivalent_decimal_coordinates_return_sample_metrics(self):
        with TemporaryDirectory() as folder:
            result = self.score(folder)
        self.assertEqual(result['reviewed'], 50)
        self.assertEqual((result['precision'], result['recall'], result['f1']), (1.0, 1.0, 1.0))
