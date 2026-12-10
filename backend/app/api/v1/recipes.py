from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import OptionalUser, RecipeRateLimit
from app.db.session import DbSession
from app.schemas.allergens import RecipeAllergenCheck
from app.schemas.nutrition import MAX_DAILY_KCAL, MIN_DAILY_KCAL, RecipeNutrition
from app.schemas.recipes import RecipeRead, RecipeRequest
from app.schemas.shopping import RecipeShoppingList
from app.services import nutrition as nutrition_service
from app.services import product_allergens as allergen_service
from app.services import recipes as service
from app.services import shopping as shopping_service
from app.services.catalog import CatalogDep, UserCatalogDep
from app.services.llm import LLMDep
from app.services.nutrition import NutritionDep
from app.services.silpo_connections import get_status as silpo_status

router = APIRouter(prefix="/recipes", tags=["recipes"])


@router.post(
    "",
    response_model=RecipeRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RecipeRateLimit],
)
async def create_recipe(
    req: RecipeRequest, db: DbSession, llm: LLMDep, user: OptionalUser
) -> RecipeRead:
    """Generate a recipe and store it; a logged-in user gets their profile and history applied."""
    recipe = await service.generate_recipe(db, llm, req, user)
    await db.commit()
    await db.refresh(recipe)
    return RecipeRead.from_model(recipe)


@router.get("/{recipe_id}", response_model=RecipeRead)
async def read_recipe(recipe_id: int, db: DbSession) -> RecipeRead:
    return RecipeRead.from_model(await service.get_recipe(db, recipe_id))


@router.get("/{recipe_id}/nutrition", response_model=RecipeNutrition)
async def read_recipe_nutrition(
    recipe_id: int,
    db: DbSession,
    provider: NutritionDep,
    daily_kcal_goal: Annotated[int | None, Query(ge=MIN_DAILY_KCAL, le=MAX_DAILY_KCAL)] = None,
) -> RecipeNutrition:
    """Calories and macros of a stored recipe from Silpo product data, optionally vs a goal."""
    return await nutrition_service.recipe_nutrition(db, provider, recipe_id, daily_kcal_goal)


@router.get("/{recipe_id}/allergens", response_model=RecipeAllergenCheck)
async def read_recipe_allergens(
    recipe_id: int, db: DbSession, catalog: CatalogDep, user: OptionalUser
) -> RecipeAllergenCheck:
    """Allergens of the Silpo products behind a recipe's ingredients, checked against the
    logged-in user's allergies. A product with no data is reported as unknown, never as safe."""
    return await allergen_service.recipe_allergen_check(db, catalog, recipe_id, user)


@router.get("/{recipe_id}/shopping-list", response_model=RecipeShoppingList)
async def read_recipe_shopping_list(
    recipe_id: int,
    db: DbSession,
    catalog: CatalogDep,
    user_catalog: UserCatalogDep,
    user: OptionalUser,
) -> RecipeShoppingList:
    """What to buy at Silpo for the ingredients the user does not have: product, packs or kg,
    price, and vetted alternatives when a product is out of stock or short. With the user's own
    Silpo account connected, it is searched in their store (`priced_in: your_store`), so the
    products can go straight into their cart."""
    own = None
    if user is not None and (await silpo_status(db, user.id)).connected:
        own = user_catalog(user.id)
    return await shopping_service.recipe_shopping_list(db, catalog, recipe_id, user, own)
