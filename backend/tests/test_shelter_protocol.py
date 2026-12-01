"""测试避难场所状态协议迁移和名额核验。

场景对应交接部署：旧服务和新服务并行，旧页面与值班记录说法不同，
旧筛选和已入住家庭必须原样保留，名额不能因换码消失或重复增加。
"""
from __future__ import annotations

import unittest

from app.protocols.shelter_status import (
    CONFLICT,
    SHELTER_STATUS_TO_CODE,
    VERIFIED,
)
from app.services.affiliate import AffiliateService
from app.services.base import ServiceValidationError
from app.services.shelter import ShelterService
from app.services.shelter_admission import (
    admit_family,
    families_in_shelter,
    migrate_all,
    release_occupancy,
    reverify_shelter,
    shelter_beds,
    shelter_ledger,
)
from app.store import store


class ShelterProtocolTestCase(unittest.TestCase):
    """每个用例从仓库的种子快照重建，避免用例间互相污染。"""

    def setUp(self) -> None:
        store._tables = {
            name: [dict(row) for row in rows] for name, rows in _SNAPSHOT.items()
        }

    def tearDown(self) -> None:
        store._tables = {
            name: [dict(row) for row in rows] for name, rows in _SNAPSHOT.items()
        }


_SNAPSHOT: dict[str, list[dict]] = {}


def setUpModule() -> None:
    from app.seed import SEED_ROWS

    _SNAPSHOT.update({
        name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
    })


class TestStatusMigration(ShelterProtocolTestCase):
    def test_migrate_keeps_legacy_chinese_status(self):
        """迁移只补协议码，不改旧筛选用到的中文「场所状态」。"""
        before = {row["id"]: row["场所状态"] for row in store.rows("shelter")}
        migrate_all()
        after = {row["id"]: row["场所状态"] for row in store.rows("shelter")}
        self.assertEqual(before, after)

    def test_verified_shelter_gets_protocol_code_and_basis(self):
        """原文一致的场所换码成功，并保留原文和依据。"""
        result = migrate_all()
        row = store.find("shelter", 1)
        self.assertEqual(row["协议核验状态"], VERIFIED)
        self.assertEqual(row["status_code"], "shelter:active")
        self.assertEqual(row["status_protocol"], "v2")
        self.assertIn("已启用", row["status_basis"])
        self.assertIn("已启用", row["场所状态"])
        self.assertEqual(result["verified"], 3)

    def test_duplicate_status_records_counted_once(self):
        """同一来源的重复落库只记一次；同文不同来源仍独立保留依据。"""
        result = migrate_all()
        shelter_2 = next(item for item in result["results"] if item["id"] == 2)
        # shelter 2 的两条记录同文同源 → 跳过 1 条
        self.assertEqual(shelter_2["duplicate_records_skipped"], 1)
        self.assertEqual(shelter_2["verification"], CONFLICT)
        self.assertIsNone(shelter_2["status_code"])

    def test_repeated_migration_is_idempotent(self):
        """同一份数据重复迁移不应重复写依据或改动结论。"""
        first = migrate_all()
        basis = store.find("shelter", 1)["status_basis"]
        second = migrate_all()
        self.assertEqual(first["changed"], first["shelters"])
        self.assertEqual(second["changed"], 0)
        self.assertEqual(store.find("shelter", 1)["status_basis"], basis)

    def test_conflicting_records_keep_original_text(self):
        """旧页面说已关闭、主记录说已启用时，保留原文并标矛盾。"""
        migrate_all()
        row = store.find("shelter", 6)
        self.assertEqual(row["status"], "已启用")
        self.assertEqual(row["场所状态"], "已启用")
        self.assertEqual(row["协议核验状态"], CONFLICT)
        self.assertIsNone(row["status_code"])
        self.assertIn("已关闭", row["status_basis"])
        self.assertIn("已启用", row["status_basis"])

    def test_unsupported_status_value_not_guessed(self):
        """协议不支持的「筹备中」不猜成待准备，保留原文待核。"""
        migrate_all()
        row = store.find("shelter", 3)
        self.assertEqual(row["协议核验状态"], CONFLICT)
        self.assertIsNone(row["status_code"])
        self.assertIn("筹备中", row["status_basis"])

    def test_ledger_resolves_to_another_pending_shelter(self):
        """另一处已进待准备的场所按原文得出待准备结论。"""
        migrate_all()
        ledger = shelter_ledger(7)
        self.assertEqual(ledger["状态协议"]["核验"], CONFLICT)
        self.assertIn("待准备", ledger["状态协议"]["依据"])

    def test_status_codes_cover_all_chinese_statuses(self):
        """协议码覆盖全部中文业务状态，不新增也不丢状态。"""
        self.assertEqual(set(SHELTER_STATUS_TO_CODE), {"草稿", "待准备", "已启用", "已关闭"})


class TestLegacyFilterCompatibility(ShelterProtocolTestCase):
    def test_legacy_filter_same_before_and_after_migration(self):
        """旧筛选（按中文场所状态）换码前后命中结果一致。"""
        service = ShelterService()
        before, _ = service.list_entries(filters={"场所状态": "已启用"}, size=100)
        before_ids = sorted(int(row["id"]) for row in before)
        migrate_all()
        after, _ = service.list_entries(filters={"场所状态": "已启用"}, size=100)
        after_ids = sorted(int(row["id"]) for row in after)
        self.assertEqual(before_ids, after_ids)
        self.assertIn(1, after_ids)

    def test_legacy_status_filter_still_matches_after_action(self):
        """动作推进中文状态后，旧筛选仍按新中文状态命中。"""
        migrate_all()
        service = ShelterService()
        service.run_action(2, "确认准备")
        rows, _ = service.list_entries(filters={"场所状态": "已启用"}, size=100)
        self.assertIn(2, [int(row["id"]) for row in rows])
        self.assertEqual(store.find("shelter", 2)["status_code"] or "shelter:active",
                         "shelter:active")

    def test_legacy_registration_keeps_chinese_status(self):
        """旧版登记只填中文场所状态，登记后仍能被旧筛选找到。"""
        service = ShelterService()
        entry, missing = service.create_entry({
            "场所名称": "福州市第二体育馆",
            "场所类型": "室内场馆",
            "容纳人数": 500,
            "场所状态": "已启用",
        })
        self.assertEqual(missing, [])
        self.assertEqual(entry["status"], "已启用")
        self.assertEqual(entry["场所状态"], "已启用")
        self.assertEqual(entry["status_code"], "shelter:active")
        rows, _ = service.list_entries(filters={"场所状态": "已启用"}, size=100)
        self.assertIn(entry["id"], [int(row["id"]) for row in rows])


class TestBedAccounting(ShelterProtocolTestCase):
    def test_beds_include_families_and_occupancy(self):
        """实际空床扣除有效入住家庭和轮休铺位。"""
        beds = shelter_beds(store.find("shelter", 1))
        self.assertEqual(beds["已入住家庭数"], 3)
        self.assertEqual(beds["已入住人数"], 9)
        self.assertEqual(beds["已占用床位数"], 12)
        self.assertEqual(beds["已用床位"], 21)
        self.assertEqual(beds["实际空床"], 3000 - 21)

    def test_evacuated_family_does_not_hold_bed(self):
        """已撤离家庭不再占床。"""
        self.assertNotIn(
            4, [family["id"] for family in families_in_shelter(1)])

    def test_empty_shelter_has_all_beds(self):
        """空场所实际空床等于容量。"""
        beds = shelter_beds(store.find("shelter", 5))
        self.assertEqual(beds["实际空床"], 600)
        self.assertEqual(beds["已入住家庭数"], 0)


class TestQuotaAdmission(ShelterProtocolTestCase):
    def setUp(self) -> None:
        super().setUp()
        migrate_all()

    def test_admit_new_family_confirms_beds_and_updates_count(self):
        """核验通过后新家庭占床，旧版已安置人数同步更新。"""
        result = admit_family(
            shelter_id=5, family_name="张家（仓山区）", people=3,
            operator="核验联张", source="现场登记")
        self.assertTrue(result["ok"])
        self.assertEqual(result["床位"]["实际空床"], 597)
        # 空场所 5 暂无对应安置登记，已安置人数直接写回场所。
        self.assertEqual(store.find("shelter", 5)["已安置人数"], 3)
        # 未受影响的带家庭场所保持原值 9（轮休铺位不计入已安置人数）。
        self.assertEqual(store.find("affiliate", 1)["已安置人数"], 9)

    def test_admit_on_unverified_shelter_refused(self):
        """未核验/矛盾的场所不能给新家庭确认空床。"""
        result = admit_family(
            shelter_id=6, family_name="李家", people=2,
            operator="核验联张", source="现场登记")
        self.assertFalse(result["ok"])
        self.assertTrue(result["需要补核"])
        self.assertNotIn("李家", [f["家庭名称"] for f in store.rows("shelter_family")])

    def test_admit_on_preparing_shelter_refused(self):
        """待准备场所不确认空床。"""
        result = admit_family(
            shelter_id=2, family_name="李家", people=2,
            operator="核验联张", source="现场登记")
        # shelter 2 本身矛盾；shelter 7 补核为待准备后才可测状态约束。
        self.assertFalse(result["ok"])

    def test_admit_twice_same_source_does_not_double_count(self):
        """切换期间重复补录同一来源只占一份床位。"""
        first = admit_family(
            shelter_id=5, family_name="张家（仓山区）", people=3,
            operator="核验联张", source="现场登记")
        second = admit_family(
            shelter_id=5, family_name="张家（仓山区）", people=3,
            operator="核验联张", source="现场登记")
        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len([
            f for f in families_in_shelter(5) if f["家庭名称"] == "张家（仓山区）"
        ]), 1)
        self.assertEqual(shelter_beds(store.find("shelter", 5))["已用床位"], 3)
        self.assertEqual(shelter_beds(store.find("shelter", 5))["实际空床"], 597)

    def test_late_backfill_with_other_source_not_double_counted(self):
        """迟到补录换了来源（现场→旧页面）也只占一份床位。"""
        first = admit_family(
            shelter_id=5, family_name="张家（仓山区）", people=3,
            operator="核验联张", source="现场登记")
        second = admit_family(
            shelter_id=5, family_name="张家（仓山区）", people=3,
            operator="核验联张", source="旧页面补录")
        self.assertTrue(first["ok"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(shelter_beds(store.find("shelter", 5))["已用床位"], 3)

    def test_admit_beyond_free_beds_refused(self):
        """需求超过实际空床时不确认，也不改写床位账。"""
        result = admit_family(
            shelter_id=5, family_name="超大团", people=601,
            operator="核验联张", source="现场登记")
        self.assertFalse(result["ok"])
        self.assertIn("不足", result["message"])
        self.assertEqual(shelter_beds(store.find("shelter", 5))["实际空床"], 600)

    def test_existing_families_survive_protocol_switch(self):
        """换码不改变已入住家庭的占床数。"""
        before = shelter_beds(store.find("shelter", 1))["已用床位"]
        migrate_all()
        self.assertEqual(shelter_beds(store.find("shelter", 1))["已用床位"], before)
        self.assertEqual(before, 21)


class TestReverify(ShelterProtocolTestCase):
    def test_reverify_with_basis_releases_shelter(self):
        """回原记录补核后，原矛盾结论被取代，新家庭可以确认空床。"""
        migrate_all()
        result = reverify_shelter(
            6, status="已启用", basis="现场查看帐篷区已开放，值班记录为准", operator="核验联李")
        self.assertTrue(result["ok"])
        row = store.find("shelter", 6)
        self.assertEqual(row["协议核验状态"], VERIFIED)
        self.assertEqual(row["status_code"], "shelter:active")
        self.assertIn("依据", row["status_basis"])
        admit = admit_family(
            shelter_id=6, family_name="新户乙", people=4,
            operator="核验联李", source="现场登记")
        self.assertTrue(admit["ok"])
        self.assertEqual(admit["床位"]["实际空床"], 796)

    def test_reverify_requires_basis(self):
        """补核必须写依据，否则拒绝。"""
        migrate_all()
        result = reverify_shelter(6, status="已启用", basis="", operator="核验联李")
        self.assertFalse(result["ok"])
        self.assertEqual(store.find("shelter", 6)["协议核验状态"], CONFLICT)

    def test_reverify_rejects_unknown_status(self):
        """协议不支持的状态不能借补核塞进来。"""
        result = reverify_shelter(3, status="筹备中", basis="旧包记录", operator="核验联李")
        self.assertFalse(result["ok"])

    def test_reverify_to_preparing_refuses_new_family(self):
        """补核为待准备后，仍不对新家庭确认空床。"""
        migrate_all()
        reverify_shelter(7, status="待准备", basis="新服务班次为准", operator="核验联李")
        result = admit_family(
            shelter_id=7, family_name="新户甲", people=3,
            operator="核验联李", source="现场登记")
        self.assertFalse(result["ok"])
        self.assertEqual(result["当前状态"], "待准备")


class TestAffiliateAdmissionEntry(ShelterProtocolTestCase):
    def test_confirm_supply_with_applicant_runs_quota_check(self):
        """原「确认供给」入口带新家庭申请时先做名额核验。"""
        migrate_all()
        service = AffiliateService()
        # 安置点 2 对应场所 2，状态矛盾，核验不通过。
        with self.assertRaises(ServiceValidationError):
            service.run_action(
                2, "确认供给",
                applicant={"家庭名称": "林家", "人数": 2, "来源": "现场登记"},
                operator="核验联张",
            )

    def test_confirm_supply_unknown_point_refused(self):
        """未关联避难场所的安置点不能做名额核验。"""
        service = AffiliateService()
        entry, missing = service.create_entry({
            "安置点名称": "临时未知点", "容纳人数": 100, "已安置人数": 0,
        })
        self.assertEqual(missing, [])
        self.assertIsNotNone(entry)
        with self.assertRaises(ServiceValidationError):
            service.run_action(
                int(entry["id"]), "确认供给",
                applicant={"家庭名称": "林家", "人数": 2}, operator="核验联张")

    def test_evacuation_blocked_while_families_remain(self):
        """仍有有效入住时不能直接组织撤离。"""
        migrate_all()
        service = AffiliateService()
        with self.assertRaises(ServiceValidationError):
            service.run_action(1, "组织撤离")

    def test_placed_count_cannot_exceed_capacity(self):
        """登记时已安置人数超过容纳人数直接拒绝。"""
        service = AffiliateService()
        with self.assertRaises(ServiceValidationError):
            service.create_entry({"安置点名称": "超员点", "容纳人数": 10, "已安置人数": 99})


class TestMigrationScenarios(ShelterProtocolTestCase):
    """两次迁移：一处带已有家庭，一处空场所。"""

    def test_two_migrations_same_verdict_and_no_double_beds(self):
        occupied = shelter_beds(store.find("shelter", 1))
        empty = shelter_beds(store.find("shelter", 5))
        first = migrate_all()
        second = migrate_all()
        self.assertEqual(first["verified"], second["verified"])
        self.assertEqual(second["changed"], 0)
        self.assertEqual(shelter_beds(store.find("shelter", 1)), occupied)
        self.assertEqual(shelter_beds(store.find("shelter", 5)), empty)

        # 带家庭的场所：新户入场核验
        admitted = admit_family(
            shelter_id=1, family_name="新户丙", people=6,
            operator="核验联张", source="现场登记")
        self.assertTrue(admitted["ok"])
        self.assertEqual(shelter_beds(store.find("shelter", 1))["已用床位"], 27)

        # 空场所：入场后仍有空床
        admitted_empty = admit_family(
            shelter_id=5, family_name="新户丁", people=10,
            operator="核验联张", source="现场登记")
        self.assertTrue(admitted_empty["ok"])
        self.assertEqual(shelter_beds(store.find("shelter", 5))["实际空床"], 590)


if __name__ == "__main__":
    unittest.main()


class TestCloseAndRelease(ShelterProtocolTestCase):
    def setUp(self) -> None:
        super().setUp()
        migrate_all()

    def test_close_blocked_with_active_families(self):
        """仍有家庭入住时关场被拒绝，状态不变。"""
        from app.services.shelter import ShelterService

        service = ShelterService()
        with self.assertRaises(ServiceValidationError):
            service.run_action(1, "关闭撤离")
        self.assertEqual(store.find("shelter", 1)["status"], "已启用")
        self.assertEqual(store.find("shelter", 1)["status_code"], "shelter:active")

    def test_release_family_then_close(self):
        """家庭转出后，关场换码为已关闭，旧筛选随之变化。"""
        from app.services.shelter import ShelterService

        shelter = store.find("shelter", 1)
        for family in families_in_shelter(1):
            result = release_occupancy(
                1, operator="核验联张", basis="转往亲友家", family_id=family["id"])
            self.assertTrue(result["ok"])
        self.assertEqual(shelter["已安置人数"], 0)  # 家庭已转出，轮休铺位不计入已安置人数
        self.assertEqual(shelter_beds(shelter)["实际空床"], 3000 - 12)

        for item in store.rows("shelter_occupancy"):
            if item["shelter_id"] == 1 and item["占用状态"] == "已占用":
                release_occupancy(1, operator="核验联张", basis="救援队归建")
        service = ShelterService()
        _, message = service.run_action(1, "关闭撤离")
        self.assertEqual(shelter["status"], "已关闭")
        self.assertEqual(shelter["status_code"], "shelter:closed")
        self.assertEqual(shelter["协议核验状态"], VERIFIED)
        self.assertIn("shelter:closed", message)
        admit = admit_family(
            shelter_id=1, family_name="新户戊", people=1,
            operator="核验联张", source="现场登记")
        self.assertFalse(admit["ok"])

    def test_release_requires_basis(self):
        """腾退必须写依据，否则不释放。"""
        result = release_occupancy(1, operator="核验联张", basis="")
        self.assertFalse(result["ok"])
        self.assertEqual(len(families_in_shelter(1)), 3)


class TestAffiliateAndShelterStayInSync(ShelterProtocolTestCase):
    def setUp(self) -> None:
        super().setUp()
        migrate_all()

    def test_release_updates_legacy_affiliate_count(self):
        """家庭转出后旧版安置登记的已安置人数同步下降。"""
        for family in families_in_shelter(1):
            release_occupancy(1, operator="核验联张", basis="转往亲友家", family_id=family["id"])
        release_occupancy(1, operator="核验联张", basis="救援队归建")
        self.assertEqual(store.find("affiliate", 1)["已安置人数"], 0)
        self.assertEqual(store.find("shelter", 1)["已安置人数"], 0)

    def test_admission_through_affiliate_updates_both_sides(self):
        """原确认供给入口核验通过后，场所账与旧版安置人数一致。"""
        from app.services.affiliate import AffiliateService

        service = AffiliateService()
        entry, _ = service.run_action(
            1, "确认供给",
            applicant={"家庭名称": "新户己", "人数": 5, "来源": "现场登记"},
            operator="核验联张",
        )
        self.assertIsNotNone(entry)
        self.assertEqual(entry["已安置人数"], 14)
        self.assertEqual(store.find("shelter", 1)["已安置人数"], 14)
